import os
from PyQt5.QtGui import QColor, QFont
from PyQt5.QtCore import Qt, QTimer
from datetime import datetime, time
from PyQt5.QtWidgets import QTableWidgetItem, QMessageBox, QPushButton
import pandas as pd
from pytz import timezone
IST = timezone('Asia/Kolkata')
import winsound
import sys

class PositionManager:
    # Class constants for configuration
    MAX_TOTAL_SELL_QTY = 900
    DEFAULT_TARGET = 30000.0
    DEFAULT_SL = -30000.0
    AUTO_REFRESH_INTERVAL = 10000  # 10 seconds
    EXIT_COOLDOWN = 300000  # 5 minutes
    
    def __init__(self, ui, client_manager):
        self.ui = ui
        self.client_manager = client_manager
        self.timer = QTimer()
        self.timer.timeout.connect(self.auto_refresh)
        self._exit_triggered = False
        self._last_update = None
        self._current_strategy = ""
        self._strategy_symbols = {}
        self._exited_all = False
        
        # Add these lines for strategy persistence with CSV

        current_date = datetime.now(IST).strftime('%Y-%m-%d')
        self._strategy_mapping_file = f"{current_date}_strategy_mapping.csv"
        self._strategy_symbol_token_map = self._load_strategy_mapping()

        # Connect UI signals
        self.ui.PositionRefreshPushButton.clicked.connect(self.update_positions)
        self.ui.SubmitPushButton.clicked.connect(self.update_target_sl)
        self.ui.AllClientsRefreshPushButton.clicked.connect(self.update_all_clients_mtm)

    def start_updates(self):
        """Start the auto-refresh timer"""
        if not self.timer.isActive():
            self.timer.start(self.AUTO_REFRESH_INTERVAL)
            self.auto_refresh()
            self.ui.log_message("System", f"Auto-refresh started ({self.AUTO_REFRESH_INTERVAL//1000}s interval)")

    def stop_updates(self):
        """Stop the auto-refresh timer"""
        if self.timer.isActive():
            self.timer.stop()
            self.ui.log_message("System", "Auto-refresh stopped")

    def auto_refresh(self):
        """Automatically refresh positions and check for exit conditions"""
        try:
            update_time = datetime.now(IST)
            self._last_update = update_time.strftime("%H:%M:%S")
            
            self.update_positions()
            self.update_all_clients_mtm()

            current_time = update_time.time()
            if time(15, 15) <= current_time <= time(15, 16) and not self._exit_triggered:
                self._trigger_exit("Market close time reached")
                #self.exit_all_positions()
                self._exit_triggered = True

            self.ui.statusBar().showMessage(f"Last update: {self._last_update}", 5000)

        except Exception as e:
            self.ui.log_message("RefreshError", f"Auto-refresh failed: {str(e)}")

    def update_positions(self):
        """Main method to update positions table - restored from original code"""
        try:
            if not hasattr(self, 'client_manager') or not self.client_manager.clients:
                self.ui.log_message("System", "No clients available")
                return

            client_name, client_id, primary_client = self.client_manager.clients[0]

            # ---- Target & SL ----
            try:
                target_text = self.ui.TargetQEdit.text().strip()
                sl_text = self.ui.SLQLine.text().strip()

                if not target_text:
                    target = self.DEFAULT_TARGET
                    self.ui.TargetQEdit.setText(str(target))
                    self.ui.log_message("System", f"Using default Target: {target}")
                else:
                    target = float(target_text)

                if not sl_text:
                    sl = self.DEFAULT_SL
                    self.ui.SLQLine.setText(str(abs(sl)))
                    self.ui.log_message("System", f"Using default SL: {abs(sl)}")
                else:
                    sl = -abs(float(sl_text))

            except ValueError as e:
                self.ui.log_message("System", f"Invalid Target/SL values: {str(e)}")
                target, sl = self.DEFAULT_TARGET, self.DEFAULT_SL
                self.ui.TargetQEdit.setText(str(target))
                self.ui.SLQLine.setText(str(abs(sl)))
                self.ui.log_message("System", f"Using default values: Target={target}, SL={sl}")

            # ---- Get Positions ----
            try:
                positions = primary_client.get_positions()
                if positions is None:
                    self.ui.log_message(client_name, "Failed to get positions (None returned)")
                    return
            except Exception as e:
                self.ui.log_message(client_name, f"Error fetching positions: {str(e)}")
                return

            # Update strategy tracking for any positions (including existing ones)
            self.update_strategy_tracking(positions)

            self.ui.PositionTable.setRowCount(0)
            self.ui.PositionTable.setColumnCount(13)
            current_position_symbols = set()

            if not positions:
                self.ui.log_message(client_id, "No positions found")
                self.position_symbols = current_position_symbols
                return

            total_mtm = 0
            total_pnl = 0
            rows_data = []
            invalid_positions = 0
            total_sell_qty = 0  # Initialize total sell quantity counter
            total_raw_mtm = 0

            for pos in positions:
                try:
                    symbol = pos.get("tsym", "")
                    if not symbol:
                        invalid_positions += 1
                        continue

                    pe_ce = 'CE' if 'C' in symbol else 'PE' if 'P' in symbol else None
                    token = pos.get("token", "")

                    # Use the original conversion logic
                    buy_qty = (
                        int(float(pos.get("totbuyqty") or 0))
                        or int(float(pos.get("cfbuyqty") or 0))
                        or int(float(pos.get("daybuyqty") or 0))
                    )
                    sell_qty = (
                        int(float(pos.get("totsellqty") or 0))
                        or int(float(pos.get("cfsellqty") or 0))
                        or int(float(pos.get("daysellqty") or 0))
                    )
                    net_qty = int(float(pos.get("netqty") or 0))

                    total_sell_qty += sell_qty  # Accumulate sell quantities

                    # Prices - use original logic
                    buy_price = (
                        float(pos.get("netupldprc") or 0)
                        or float(pos.get("totbuyavgprc") or 0)
                        or float(pos.get("cfbuyavgprc") or 0)
                        or float(pos.get("daybuyavgprc") or 0)
                    )
                    sell_price = (
                        float(pos.get("netupldprc") or 0)
                        or float(pos.get("totsellavgprc") or 0)
                        or float(pos.get("cfsellavgprc") or 0)
                        or float(pos.get("daysellavgprc") or 0)
                    )

                    if net_qty < 0:
                        buy_price = 0.0
                    elif net_qty > 0:
                        sell_price = 0.0

                    ltp = float(pos.get("lp") or 0)
                    mtm = float(pos.get("urmtom") or 0)
                    pnl = float(pos.get("rpnl") or 0)
                    product = pos.get("s_prdt_ali", "")
                    if net_qty < 0:  # Short position
                        raw_mtm = (sell_price - ltp) * abs(net_qty)
                    elif net_qty > 0:  # Long position  
                        raw_mtm = (ltp - buy_price) * net_qty
                    else:  # Flat position
                        raw_mtm = 0
                    
                    # Get strategy for this symbol
                    strategy = self.get_strategy_for_position(symbol, token)

                    if net_qty != 0:
                        current_position_symbols.add(symbol)

                    total_mtm += mtm
                    total_pnl += pnl
                    total_raw_mtm += raw_mtm
                    row_data = {
                                "symbol": symbol,
                                "pe_ce": pe_ce,
                                "token": token,
                                "buy_qty": buy_qty,
                                "sell_qty": sell_qty,
                                "net_qty": net_qty,
                                "buy_price": buy_price,
                                "sell_price": sell_price,
                                "ltp": ltp,
                                "mtm": mtm,
                                "pnl": pnl,
                                "raw_mtm": raw_mtm,
                                "product": product,
                                "strategy": strategy,
                                "has_action": net_qty != 0,
                            }
                    rows_data.append(row_data)

                except Exception as e:
                    invalid_positions += 1
                    self.ui.log_message("DataError", f"Error processing position: {str(e)}")
                    continue

            self.ui.log_message("DEBUG", f"Total sell quantity = {total_sell_qty}")
            # Safety check: total sell quantity across all symbols
            if total_sell_qty > self.MAX_TOTAL_SELL_QTY:
                winsound.Beep(1000, 1000)
                winsound.Beep(1500, 1000)
                self.exit_all_positions()
                QTimer.singleShot(3000, self._close_application)
                self.ui.log_message("TradeLimit", f"Total sell quantity {total_sell_qty} exceeded {self.MAX_TOTAL_SELL_QTY} - exiting")
                return

            # Sort: Shorts → Longs → Flats
            rows_data.sort(key=lambda x: (0 if x["net_qty"] < 0 else 1 if x["net_qty"] > 0 else 2))

            # ---- Update Table ----
            for row_idx, row_data in enumerate(rows_data):
                self.ui.PositionTable.insertRow(row_idx)

                items = [
                        QTableWidgetItem(row_data["symbol"]),
                        QTableWidgetItem(row_data["pe_ce"]),
                        QTableWidgetItem(str(row_data["buy_qty"])),
                        QTableWidgetItem(str(row_data["sell_qty"])),
                        QTableWidgetItem(str(row_data["net_qty"])),
                        QTableWidgetItem(f"{row_data['sell_price']:.2f}"),
                        QTableWidgetItem(f"{row_data['buy_price']:.2f}"),
                        QTableWidgetItem(f"{row_data['ltp']:.2f}"),
                        QTableWidgetItem(f"{row_data['mtm']:.2f}"),
                        QTableWidgetItem(f"{row_data['pnl']:.2f}"),
                        QTableWidgetItem(row_data["product"]),
                        QTableWidgetItem(row_data.get("strategy", "")),
                    ]

                for col, item in enumerate(items):
                    item.setTextAlignment(Qt.AlignCenter)
                    if col in [2, 3, 4]:
                        value = int(item.text())
                        if col == 2 and value > 0:
                            item.setForeground(QColor("green"))
                        elif col == 3 and value > 0:
                            item.setForeground(QColor("red"))
                        elif col == 4:
                            item.setForeground(QColor("green") if value > 0 else QColor("red") if value < 0 else QColor("black"))
                    elif col in [8, 9]:
                        value = float(item.text())
                        item.setForeground(QColor("green") if value > 0 else QColor("red") if value < 0 else QColor("black"))

                    self.ui.PositionTable.setItem(row_idx, col, item)

                if row_data["has_action"]:
                    btn = QPushButton("Exit", self.ui.PositionTable)
                    btn.setStyleSheet("""
                        QPushButton {
                            background-color: #ff6666;
                            color: white;
                            border: none;
                            padding: 5px;
                            border-radius: 3px;
                        }
                        QPushButton:hover {
                            background-color: #ff4444;
                        }
                    """)
                    btn.clicked.connect(
                        lambda _, n=client_name, s=row_data["symbol"]: self.exit_all_positions(client_name=n, symbol=s)
                    )
                    self.ui.PositionTable.setCellWidget(row_idx, 12, btn)

            # ---- Totals ----
            current_mtm = total_mtm + total_pnl
            # Update MTM display with both values
            self.update_mtm_display(current_mtm, total_raw_mtm)
            self.ui.log_message(
                client_name,
                f"Positions updated - Valid: {len(rows_data)}, Invalid: {invalid_positions}, MTM: {total_mtm:.2f}, PnL: {total_pnl:.2f}, Current MTM: {current_mtm:.2f}, Raw MTM: {total_raw_mtm:.2f}"
            )

            self.save_positions_to_csv(rows_data)
            self.ui.statusBar().showMessage(f"Positions updated for {client_id} ({len(rows_data)} valid)")
            self.position_symbols = current_position_symbols

            # ---- Exit logic ----
            if not hasattr(self, '_exited_all') or not self._exited_all:
                if current_mtm >= target:
                    self.ui.log_message("System", f"Target reached ({current_mtm:.2f} >= {target:.2f})")
                    self.exit_all_positions()
                    self._exited_all = True
                    QTimer.singleShot(self.EXIT_COOLDOWN, self.reset_exit_flag)
                elif current_mtm <= sl:
                    self.ui.log_message("System", f"SL triggered ({current_mtm:.2f} <= {sl:.2f})")
                    self.exit_all_positions()
                    self._exited_all = True
                    QTimer.singleShot(self.EXIT_COOLDOWN, self.reset_exit_flag)

        except Exception as e:
            error_msg = f"Position update failed: {str(e)}"
            self.ui.log_message("PositionError", error_msg)
            QMessageBox.critical(self.ui, "Error", error_msg)

    def update_mtm_display(self, mtm_value, raw_mtm_value=None):
        """Update the MTMQL and MTMShowQLabel with the combined MTM value"""
        try:
            if mtm_value is None:
                self.ui.MTMQL.setText("N/A")
                self.ui.MTMShowQLabel.setText("N/A")
                self.ui.MTMShowQLabelPayOff.setText("N/A")
                self.ui.RawMTMQL.setText("N/A")
                return
                
            mtm_text = f"MTM: {mtm_value:+,.2f}"
            self.ui.MTMQL.setText(mtm_text)
            self.ui.MTMShowQLabel.setText(mtm_text)
            self.ui.MTMShowQLabelPayOff.setText(mtm_text)
            
            # Add RawMTMQL display
            if raw_mtm_value is not None:
                raw_mtm_text = f"Raw MTM: {raw_mtm_value:+,.2f}"
                self.ui.RawMTMQL.setText(raw_mtm_text)
                if raw_mtm_value > 0:
                    self.ui.RawMTMQL.setStyleSheet("color: green; font-weight: bold;")
                elif raw_mtm_value < 0:
                    self.ui.RawMTMQL.setStyleSheet("color: red; font-weight: bold;")
                else:
                    self.ui.RawMTMQL.setStyleSheet("color: white; font-weight: bold;")
            
            if mtm_value > 0:
                style = "color: green; font-weight: bold;"
            elif mtm_value < 0:
                style = "color: red; font-weight: bold;"
            else:
                style = "color: white; font-weight: bold;"
                
            self.ui.MTMQL.setStyleSheet(style)
            self.ui.MTMShowQLabel.setStyleSheet(style)
            self.ui.MTMShowQLabelPayOff.setStyleSheet(style)
            
        except Exception as e:
            self.ui.log_message("MTMError", f"Failed to update MTM display: {str(e)}")
            self.ui.MTMQL.setText("Error")
            self.ui.MTMShowQLabel.setText("Error")
            self.ui.MTMShowQLabelPayOff.setText("Error")
            self.ui.RawMTMQL.setText("Error")

            
    def update_all_clients_mtm(self):
        """Update MTM for all clients in the clients table"""
        try:
            if not self._validate_dependencies():
                return

            self.ui.AllClientsTable.setRowCount(0)
            
            # Ensure we have clients to process
            if not hasattr(self.client_manager, 'clients') or not self.client_manager.clients:
                self.ui.log_message("MTMError", "No clients available in client_manager")
                return
                
            successful_updates = 0
                
            for row, (name, client_id, client) in enumerate(self.client_manager.clients):
                try:
                    # Get positions with error handling
                    positions = []
                    try:
                        positions = client.get_positions() or []
                    except Exception as e:
                        self.ui.log_message("MTMError", f"Failed to get positions for {name}: {str(e)}")
                        positions = []
                    
                    # Calculate MTM and PnL with default values if calculation fails
                    try:
                        mtm = sum(float(p.get("urmtom", 0)) for p in positions)
                        pnl = sum(float(p.get("rpnl", 0)) for p in positions)
                    except (ValueError, AttributeError):
                        mtm = 0.0
                        pnl = 0.0
                    
                    # Add row to table
                    self.ui.AllClientsTable.insertRow(row)
                    
                    items = [
                        self._create_table_item(name, bold=True),
                        self._create_table_item(f"{mtm:+,.2f}", color='green' if mtm >= 0 else 'red'),
                        self._create_table_item(f"{pnl:+,.2f}", color='green' if pnl >= 0 else 'red')
                    ]
                    
                    for col, item in enumerate(items):
                        self.ui.AllClientsTable.setItem(row, col, item)
                    
                    successful_updates += 1
                    
                except Exception as e:
                    self.ui.log_message("MTMError", f"Error processing client {name}: {str(e)}")
                    continue
                    
            self.ui.log_message("MTM", f"Successfully updated {successful_updates}/{len(self.client_manager.clients)} client MTMs")

        except Exception as e:
            self.ui.log_message("MTMError", f"Client MTM update failed: {str(e)}")
            raise

    def exit_all_positions(self, client_name=None, symbol=None):
        """Exit positions with optional filters"""
        try:
            if not self._validate_dependencies():
                return
            for name, client_id, client in self.client_manager.clients:
                if client_name and name != client_name:
                    continue
                    
                positions = client.get_positions() or []
                for pos in positions:
                    if symbol and pos.get("tsym") != symbol:
                        continue   
                    net_qty = int(float(pos.get("netqty", 0)))
                    if net_qty != 0:
                        # FIXED: Determine correct exit side
                        # If net_qty is negative (sold position), we need to BUY to exit
                        # If net_qty is positive (bought position), we need to SELL to exit
                        side = "B" if net_qty < 0 else "S"
                        client.place_order(
                            buy_or_sell=side,
                            product_type="M",
                            exchange="NFO",
                            tradingsymbol=pos["tsym"],
                            quantity=abs(net_qty),
                            discloseqty=0,                            
                            price_type="MKT",
                            price=0,         
                            trigger_price=0,  
                            retention="DAY",  
                            remarks="ManualExit" if symbol else "AutoExit"
                        )
                        action = "BUY" if side == "B" else "SELL"
                        msg = f"Exited {abs(net_qty)} {pos['tsym']} ({action}) for {name}"
                        self.ui.log_message("Exit", msg)

            self.ui.log_message("System", "Exit operation completed")
            QTimer.singleShot(3000, self.update_positions)

        except Exception as e:
            self.ui.log_message("ExitError", f"Position exit failed: {str(e)}")
            raise

    def _validate_dependencies(self):
        """Validate required dependencies are available"""
        if not self.client_manager or not self.client_manager.clients:
            self.ui.log_message("Warning", "No clients available")
            return False
        return True

    def _create_table_item(self, value, color=None, bold=False):
        """Helper to create standardized table items"""
        item = QTableWidgetItem(str(value))
        item.setTextAlignment(Qt.AlignCenter)
        
        if color:
            item.setForeground(QColor(color))
        if bold:
            font = QFont()
            font.setBold(True)
            item.setFont(font)
            
        return item

    def update_target_sl(self):
        """Handle target and SL submission"""
        target = self.ui.TargetQEdit.text()
        sl = self.ui.SLQLine.text()

        if not target or not sl:
            QMessageBox.warning(self.ui, "Warning", "Please enter both Target and SL values")
            return

        try:
            float(target)
            float(sl)
            self.ui.TargetQLToMTM.setText(target)
            self.ui.log_message("System", f"Target set to {target}, SL set to {sl}")
            QMessageBox.information(self.ui, "Success", "Target and SL values updated")
        except ValueError:
            QMessageBox.critical(self.ui, "Error", "Please enter valid numeric values")
            
    def save_positions_to_csv(self, positions_data):
        """Save all positions to CSV file in the logs folder adjacent to main_app.py"""
        try:
            # Prepare data for CSV with all positions
            output_data = []
            for pos in positions_data:

                symbol = pos.get("symbol", "")
                token = pos.get("token", "")  
                net_qty = int(pos.get("net_qty", 0))
                
                # Get strategy using both symbol and token for accurate mapping
                strategy_value = self.get_strategy_for_position(symbol, token)
                    
                output_data.append({
                    "Timestamp": datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S"),
                    "Symbol": symbol,
                    "Token": str(token),
                    "NetQty": net_qty,
                    "IsNonZero": "Yes" if net_qty != 0 else "No",
                    "BuyQty": int(pos.get("buy_qty", 0)),
                    "SellQty": int(pos.get("sell_qty", 0)),
                    "BuyPrice": float(pos.get("buy_price", 0)),
                    "SellPrice": float(pos.get("sell_price", 0)),
                    "Product": str(pos.get("product", "")),
                    "Strategy": strategy_value,
                    "LTP": float(pos.get("ltp", 0)),
                    "MTM": float(pos.get("mtm", 0)),
                    "PnL": float(pos.get("pnl", 0)),
                    "RawMTM": float(pos.get("raw_mtm", 0))
                })

            # Create filename with current date
            current_date = datetime.now(IST).strftime('%Y-%m-%d')
            filename = f"{current_date}_positions.csv"
            
            # Get the directory where main_app.py resides
            main_app_dir = os.path.dirname(os.path.abspath(__file__))
            logs_dir = os.path.join(main_app_dir, "logs")
            
            # Create logs directory if it doesn't exist
            os.makedirs(logs_dir, exist_ok=True)
            
            # Full file path
            filepath = os.path.join(logs_dir, filename)

            # Create and save DataFrame
            columns = [
                "Timestamp", "Symbol", "Token", "IsNonZero", "NetQty", 
                "BuyQty", "SellQty", "BuyPrice", "SellPrice", 
                "Product", "Strategy", "LTP", "MTM", "PnL", "RawMTM"
            ]   
            output_df = pd.DataFrame(output_data, columns=columns)
            
            # Use append mode for CSV to maintain audit log
            output_df.to_csv(
                filepath, 
                mode='w', 
                header=True, 
                index=False, 
                float_format="%.2f"
            )
                        
            self.ui.log_message("CSVExport", f"Saved {len(output_data)} positions to {filepath}")
            return True

        except Exception as e:
            self.ui.log_message("CSVExportError", f"Failed to save positions to CSV: {str(e)}")
            return False
            
    def _close_application(self):
        """Trigger application close only for trade limit violations"""
        print('Closing application due to trade limit violation')
        self.ui.log_message("System", "Closing application due to trade limit violation")
        if hasattr(self.ui, 'app'):
            self.ui.app.quit()
        else:
            sys.exit(1)                
            
    def update_strategy_tracking(self, positions, force_update=False):
        """Update strategy tracking for ALL positions (existing and new)"""
        if not self._current_strategy:
            return
            
        # Ensure _strategy_symbols exists
        if not hasattr(self, '_strategy_symbols'):
            self._strategy_symbols = {}
        
        strategy_updated = False
        
        for pos in positions:
            symbol = pos.get("tsym", "")
            net_qty = int(float(pos.get("netqty", 0)))
            
            # Only track positions with non-zero quantity
            if symbol and net_qty != 0:
                current_strategy = self._strategy_symbols.get(symbol, "")
                
                # Update if forced or if position doesn't have strategy assigned
                if force_update or not current_strategy or current_strategy != self._current_strategy:
                    self._strategy_symbols[symbol] = self._current_strategy
                    strategy_updated = True
                    self.ui.log_message("Strategy", f"Assigned '{self._current_strategy}' to position: {symbol}")
        
        if strategy_updated:
            self.ui.log_message("Strategy", f"Strategy tracking updated for {len([s for s in self._strategy_symbols if self._strategy_symbols[s] == self._current_strategy])} positions")                
            
    def on_execute_strategy_clicked(self):
        """Handle strategy execution button click"""
        try:
            strategy_name = self.ui.StrategyNameQComboBox.currentText()
            if not strategy_name:
                self.ui.log_message("Strategy", "No strategy selected")
                return
                
            self._current_strategy = strategy_name
            
            # Get current positions and update strategy tracking
            if hasattr(self.client_manager, 'clients') and self.client_manager.clients:
                _, _, primary_client = self.client_manager.clients[0]
                positions = primary_client.get_positions() or []
                self.update_strategy_tracking(positions, force_update=True)
            
            self.ui.log_message("Strategy", f"Active strategy set to: {self._current_strategy}")
            
        except Exception as e:
            self.ui.log_message("StrategyError", f"Failed to set strategy: {str(e)}")            

    def reset_exit_flag(self):
        """Reset the exit flag so positions can be exited again after cooldown"""
        self._exited_all = False
        self.ui.log_message("System", "Exit flag reset, monitoring resumed")


    def _load_strategy_mapping(self):
        """Load strategy mapping from CSV file in logs directory"""
        mapping = {}
        try:
            main_app_dir = os.path.dirname(os.path.abspath(__file__))
            logs_dir = os.path.join(main_app_dir, "logs")
            mapping_file = os.path.join(logs_dir, self._strategy_mapping_file)
            
            if os.path.exists(mapping_file):
                df = pd.read_csv(mapping_file)
                for _, row in df.iterrows():
                    key = f"{row['symbol']}_{row['token']}"
                    mapping[key] = row['strategy']
                
                self.ui.log_message("Strategy", f"Loaded {len(mapping)} strategy mappings from CSV")
        except Exception as e:
            self.ui.log_message("StrategyError", f"Failed to load strategy mapping: {str(e)}")
        
        return mapping

    def _save_strategy_mapping(self):
        """Save strategy mapping to CSV file in logs directory"""
        try:
            main_app_dir = os.path.dirname(os.path.abspath(__file__))
            logs_dir = os.path.join(main_app_dir, "logs")
            os.makedirs(logs_dir, exist_ok=True)
            
            mapping_file = os.path.join(logs_dir, self._strategy_mapping_file)
            
            # Convert mapping to DataFrame
            mapping_data = []
            for key, strategy in self._strategy_symbol_token_map.items():
                symbol, token = key.split('_', 1)
                mapping_data.append({
                    'symbol': symbol,
                    'token': token,
                    'strategy': strategy
                })
            
            if mapping_data:
                df = pd.DataFrame(mapping_data)
                df.to_csv(mapping_file, index=False, mode='w')
                self.ui.log_message("Strategy", f"Saved {len(mapping_data)} strategy mappings to CSV")
        except Exception as e:
            self.ui.log_message("StrategyError", f"Failed to save strategy mapping: {str(e)}")

    def _get_symbol_token_key(self, symbol, token):
        """Create a unique key for symbol-token combination"""
        return f"{symbol}_{token}"

    def update_strategy_tracking(self, positions, force_update=False):
        """Update strategy tracking for ALL positions using symbol-token mapping"""
        if not self._current_strategy:
            return
            
        strategy_updated = False
        
        for pos in positions:
            symbol = pos.get("tsym", "")
            token = pos.get("token", "")
            net_qty = int(float(pos.get("netqty", 0)))
            
            # Only track positions with non-zero quantity
            if symbol and token and net_qty != 0:
                key = self._get_symbol_token_key(symbol, token)
                current_strategy = self._strategy_symbol_token_map.get(key, "")
                
                # Update if forced or if position doesn't have strategy assigned
                if force_update or not current_strategy or current_strategy != self._current_strategy:
                    self._strategy_symbol_token_map[key] = self._current_strategy
                    strategy_updated = True
                    self.ui.log_message("Strategy", f"Assigned '{self._current_strategy}' to: {symbol} (Token: {token})")
        
        if strategy_updated:
            self._save_strategy_mapping()
            self.ui.log_message("Strategy", f"Strategy mapping updated with {len(self._strategy_symbol_token_map)} entries")

    def get_strategy_for_position(self, symbol, token):
        """Get strategy for a specific symbol-token combination"""
        if symbol and token:
            key = self._get_symbol_token_key(symbol, token)
            return self._strategy_symbol_token_map.get(key, "")
        return ""