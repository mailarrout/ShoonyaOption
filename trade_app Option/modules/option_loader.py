import os
import math
import time
import pandas as pd
import numpy as np
import requests
from scipy.stats import norm
from PyQt5.QtCore import QObject, pyqtSignal, Qt
from PyQt5.QtWidgets import QPushButton, QMessageBox, QTableView, QApplication
from PyQt5.QtGui import QStandardItemModel, QStandardItem, QColor, QFont
from datetime import datetime
from pytz import timezone
from zoneinfo import ZoneInfo
from modules.app_logger import logger

class OptionLoader(QObject):
    spot_updated = pyqtSignal(dict)
    chain_loaded = pyqtSignal(object)
    error_occurred = pyqtSignal(str)

    def __init__(self, ui):
        super().__init__()
        self.ui = ui
        self.IST = timezone('Asia/Kolkata')
        self.spot_price = None
        self.spot_valid = False
        self.symbol_to_token = {}
        self.show_delta = True
        self._initialize_table()
        self.ui.LoadOptionsPushButton.clicked.connect(self.load_option_chain)
        logger.log("INFO", f"OptionLoader initialized at {datetime.now(self.IST).strftime('%Y-%m-%d %H:%M:%S IST')}", self.ui)

    def _initialize_table(self):
        try:
            start_time = datetime.now(self.IST)
            self.ui.OptionQTableView.setSelectionBehavior(QTableView.SelectRows)
            self.ui.OptionQTableView.setEditTriggers(QTableView.NoEditTriggers)
            self.ui.OptionQTableView.verticalHeader().setVisible(False)
            logger.log("DEBUG", f"Option table initialized in {(datetime.now(self.IST) - start_time).total_seconds():.2f} seconds", self.ui)
        except Exception as e:
            logger.log("ERROR", f"Table initialization failed at {datetime.now(self.IST).strftime('%H:%M:%S IST')}: {str(e)}", self.ui)
            raise

    def load_option_chain(self):
        """Load the option chain with IST timestamp logging"""
        try:
            start_time = datetime.now(self.IST)
            logger.log("INFO", f"Option chain loading started at {start_time.strftime('%H:%M:%S IST')}", self.ui)
            
            if not self._validate_clients():
                logger.log("WARNING", "No valid clients found for option chain loading", self.ui)
                return
            
            self._update_spot_price()
            logger.log("INFO", f"Option chain loaded in {(datetime.now(self.IST) - start_time).total_seconds():.2f} seconds", self.ui)
        except Exception as e:
            logger.log("ERROR", f"Option chain load failed at {datetime.now(self.IST).strftime('%H:%M:%S IST')}: {str(e)}", self.ui)
            self.error_occurred.emit(str(e))

    def _update_spot_price(self):
        """Update spot price with IST timestamp logging"""
        try:
            start_time = datetime.now(self.IST)
            if not os.path.exists("NFO_symbols.txt"):
                raise FileNotFoundError("NFO_symbols.txt not found")

            df = pd.read_csv("NFO_symbols.txt")
            df = df[(df["Instrument"].str.strip() == "FUTIDX") & 
                   (df["Symbol"].str.strip() == "NIFTY")]
            
            if df.empty:
                raise ValueError("No futures data found for NIFTY")
            
            token = str(df.iloc[0]['Token'])
            client = self.ui.client_manager.clients[0][2]
            quote = client.get_quotes('NFO', token)

            if not quote or quote.get('stat') != 'Ok':
                raise ValueError("Failed to get quote")

            spot_price = float(quote.get('lp', 0))
            self.spot_price = {
                'raw': spot_price,
                'rounded': round(spot_price / 50) * 50,
                'timestamp': datetime.now(self.IST).strftime('%H:%M:%S IST')
            }
            self.spot_valid = True
                     
            self.ui.SpotPriceQLabel.setText(
                f"Raw: {spot_price:.2f} | {self.spot_price['rounded']} (Updated at {self.spot_price['timestamp']})"
            )

            logger.log("DEBUG", f"Spot price updated in {(datetime.now(self.IST) - start_time).total_seconds():.2f} seconds", self.ui)
            self._load_option_chain_data()

        except Exception as e:
            error_time = datetime.now(self.IST).strftime('%H:%M:%S IST')
            self.error_occurred.emit(f"Spot price error at {error_time}: {str(e)}")
            self.ui.SpotPriceQLabel.setText(f"Error getting spot price at {error_time}")
            self.ui.SpotPriceQLabel.setStyleSheet("color: red;")
            logger.log("ERROR", f"Spot price update failed at {error_time}: {str(e)}", self.ui)

    def _load_option_chain_data(self):
        """Load option chain data with IST timestamp handling"""
        try:
            start_time = datetime.now(self.IST)
            if not self.spot_valid:
                raise ValueError("Invalid spot price")

            strike_count = int(self.ui.StrikeNumberQLine.text())
            expiry_date_str = self.ui.ExpiryListDropDown.currentText()
            
            # Convert expiry date string to IST timezone-aware datetime
            expiry_date = pd.to_datetime(expiry_date_str, format='%d-%b-%Y').tz_localize(self.IST)
            
            df = pd.read_csv("NFO_symbols.txt")
            df['Expiry'] = pd.to_datetime(df['Expiry'].astype(str).str.strip(), 
                                        format='%d-%b-%Y', errors='coerce').dt.tz_localize(self.IST)
            df = df[(df["Instrument"].str.strip() == "OPTIDX") &
                   (df["Symbol"].str.strip() == "NIFTY") &
                   (df['Expiry'] == expiry_date)]
            
            if df.empty:
                raise ValueError(f"No option data found for NIFTY with expiry {expiry_date_str}")
            
            min_strike = self.spot_price['rounded'] - (strike_count * 50)
            max_strike = self.spot_price['rounded'] + (strike_count * 50)
            
            df = df[(df['StrikePrice'] >= min_strike) & 
                   (df['StrikePrice'] <= max_strike)]
            
            strikes_with_both = []
            for strike in df['StrikePrice'].unique():
                ce_count = len(df[(df['StrikePrice'] == strike) & (df['OptionType'] == 'CE')])
                pe_count = len(df[(df['StrikePrice'] == strike) & (df['OptionType'] == 'PE')])
                if ce_count > 0 and pe_count > 0:
                    strikes_with_both.append(strike)
            
            df = df[df['StrikePrice'].isin(strikes_with_both)]
            
            model = self._create_option_model(df)
            self.ui.OptionQTableView.setModel(model)
            self.chain_loaded.emit(model)
            
            logger.log("INFO", f"Option chain loaded in {(datetime.now(self.IST) - start_time).total_seconds():.2f} seconds", self.ui)

        except Exception as e:
            error_time = datetime.now(self.IST).strftime('%H:%M:%S IST')
            self.error_occurred.emit(f"Option chain error at {error_time}: {str(e)}")
            logger.log("ERROR", f"Option chain load failed at {error_time}: {str(e)}", self.ui)

    def _create_option_model(self, df):
        """Create option chain model with IST timestamp in logging"""
        try:
            start_time = datetime.now(self.IST)
            model = QStandardItemModel()
            
            # MODIFIED HEADERS - Add Delta columns conditionally
            if self.show_delta:
                headers = ["CE Symbol", "CE Delta", "CE LTP", "CE Buy", "CE Sell",
                        "Strike", "PE Symbol", "PE LTP", "PE Delta", "PE Buy", "PE Sell"]
                widths = [200, 60, 60, 80, 80, 60, 200, 60, 60, 80, 80]  # Updated widths
            else:
                headers = ["CE Symbol", "CE LTP", "CE Buy", "CE Sell",
                        "Strike", "PE Symbol", "PE LTP", "PE Buy", "PE Sell"]
                widths = [200, 60, 80, 80, 60, 200, 60, 80, 80]
            
            model.setColumnCount(len(headers))
            model.setHorizontalHeaderLabels(headers)
            
            for i, width in enumerate(widths):
                self.ui.OptionQTableView.setColumnWidth(i, width)

            self.ui.OptionQTableView.setModel(None)
            self.ui.OptionQTableView.setModel(model)

            client = self.ui.client_manager.clients[0][2]
            self.symbol_to_token = {}

            # Get NSE delta values for all strikes
            expiry_date_str = self.ui.ExpiryListDropDown.currentText()
            nse_deltas = self._get_nse_deltas(expiry_date_str)
            
            for row, strike in enumerate(sorted(df['StrikePrice'].unique())):
                ce_rows = df[(df['StrikePrice'] == strike) & (df['OptionType'] == 'CE')]
                pe_rows = df[(df['StrikePrice'] == strike) & (df['OptionType'] == 'PE')]

                if ce_rows.empty or pe_rows.empty:
                    continue

                ce_data = ce_rows.iloc[0]
                pe_data = pe_rows.iloc[0]

                self.symbol_to_token[ce_data['TradingSymbol']] = str(ce_data['Token'])
                self.symbol_to_token[pe_data['TradingSymbol']] = str(pe_data['Token'])

                ce_ltp = self._get_quote(client, ce_data['Token'])
                pe_ltp = self._get_quote(client, pe_data['Token'])
                
                # Get delta values from NSE data
                ce_delta = nse_deltas.get((strike, 'CE'), 0.0)
                pe_delta = nse_deltas.get((strike, 'PE'), 0.0)

                items = []
                for col in range(len(headers)):
                    item = QStandardItem()
                    item.setTextAlignment(Qt.AlignCenter)
                    items.append(item)
                    model.setItem(row, col, item)

                items[0].setText(ce_data['TradingSymbol'])
                if self.show_delta:
                    items[1].setText(f"{ce_delta:.2f}")  # Changed from .3f to .2f for percentage display
                    items[2].setText(f"{ce_ltp:.2f}" if isinstance(ce_ltp, float) else str(ce_ltp))
                    items[5].setText(str(strike))
                    items[6].setText(pe_data['TradingSymbol'])
                    items[7].setText(f"{pe_ltp:.2f}" if isinstance(pe_ltp, float) else str(pe_ltp))
                    items[8].setText(f"{pe_delta:.2f}")  # Changed from .3f to .2f for percentage display
                else:
                    items[1].setText(f"{ce_ltp:.2f}" if isinstance(ce_ltp, float) else str(ce_ltp))
                    items[4].setText(str(strike))
                    items[5].setText(pe_data['TradingSymbol'])
                    items[6].setText(f"{pe_ltp:.2f}" if isinstance(pe_ltp, float) else str(pe_ltp))

                # CREATE BUTTONS (this part remains the same)
                ce_buy = self._create_action_button("BUY", ce_data['TradingSymbol'], "#90EE90", "#76D7C4")
                ce_sell = self._create_action_button("SELL", ce_data['TradingSymbol'], "#FFA07A", "#F08080")
                pe_buy = self._create_action_button("BUY", pe_data['TradingSymbol'], "#90EE90", "#76D7C4")
                pe_sell = self._create_action_button("SELL", pe_data['TradingSymbol'], "#FFA07A", "#F08080")

                # UPDATE BUTTON POSITIONING BASED ON DELTA TOGGLE
                if self.show_delta:
                    self.ui.OptionQTableView.setIndexWidget(model.index(row, 3), ce_buy)
                    self.ui.OptionQTableView.setIndexWidget(model.index(row, 4), ce_sell)
                    self.ui.OptionQTableView.setIndexWidget(model.index(row, 9), pe_buy)
                    self.ui.OptionQTableView.setIndexWidget(model.index(row, 10), pe_sell)
                else:
                    self.ui.OptionQTableView.setIndexWidget(model.index(row, 2), ce_buy)
                    self.ui.OptionQTableView.setIndexWidget(model.index(row, 3), ce_sell)
                    self.ui.OptionQTableView.setIndexWidget(model.index(row, 7), pe_buy)
                    self.ui.OptionQTableView.setIndexWidget(model.index(row, 8), pe_sell)

                rounded_spot = round(self.spot_price['raw'] / 50) * 50
                if strike == rounded_spot:
                    self._highlight_row(model, row, "#6272A4")    

                # Get current positions directly
                position_symbols = set()
                try:
                    client = self.ui.client_manager.clients[0][2]
                    positions = client.get_positions() or []
                    for pos in positions:
                        symbol = pos.get("tsym", "").strip()
                        net_qty = int(float(pos.get("netqty", 0)))
                        if symbol and net_qty != 0:  
                            position_symbols.add(symbol)
                except Exception as e:
                    logger.log("ERROR", f"Failed to get positions: {str(e)}", self.ui)

                # Check if current symbols are in positions
                if ce_data['TradingSymbol'].strip() in position_symbols:
                    highlight_cols = [0, 1, 2, 3, 4] if self.show_delta else [0, 1, 2, 3]
                    self._highlight_row_columns(model, row, highlight_cols, "#FF6B6B", bold=True)

                if pe_data['TradingSymbol'].strip() in position_symbols:
                    highlight_cols = [6, 7, 8, 9, 10] if self.show_delta else [5, 6, 7, 8]
                    self._highlight_row_columns(model, row, highlight_cols, "#FF6B6B", bold=True)


            self.ui.OptionQTableView.resizeColumnsToContents()
            self.ui.OptionQTableView.viewport().update()
            QApplication.processEvents()
            
            logger.log("DEBUG", f"Option model created in {(datetime.now(self.IST) - start_time).total_seconds():.2f} seconds", self.ui)
            return model

        except Exception as e:
            logger.log("ERROR", f"Failed to create option model at {datetime.now(self.IST).strftime('%H:%M:%S IST')}: {str(e)}", self.ui)
            raise

    def _nse_session(self):
        """
        Build a session that passes NSE's basic anti-bot checks.
        """
        s = requests.Session()
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            ),
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "en-US,en;q=0.9",
            "Referer": "https://www.nseindia.com/option-chain",
            "Connection": "keep-alive",
        }
        s.headers.update(headers)

        # Warm up cookies via homepage + option-chain page
        for url in ("https://www.nseindia.com", "https://www.nseindia.com/option-chain"):
            try:
                s.get(url, timeout=10)
            except requests.RequestException:
                pass
            time.sleep(0.3)  # be gentle
        return s

    def _fetch_option_chain(self, symbol="NIFTY"):
        """
        Returns: (df, underlying_spot)
        df is the raw 'records.data' list as a DataFrame.
        """
        s = self._nse_session()
        url = f"https://www.nseindia.com/api/option-chain-indices?symbol={symbol}"
        # a couple of soft retries for 401/429
        for attempt in range(4):
            resp = s.get(url, timeout=15)
            if resp.status_code == 200:
                data = resp.json()
                records = data.get("records", {}).get("data", [])
                underlying_value = data.get("records", {}).get("underlyingValue", None)
                return pd.DataFrame(records), underlying_value
            # brief backoff then re-warm cookies
            time.sleep(0.7 * (attempt + 1))
            _ = s.get("https://www.nseindia.com/option-chain", timeout=10)
        resp.raise_for_status()  # if we're here, raise

    def _time_to_expiry_yrs(self, expiry_str, now_ist=None):
        """
        T in years using Asia/Kolkata and 15:30 IST as the expiry moment.
        """
        if now_ist is None:
            now_ist = datetime.now(ZoneInfo("Asia/Kolkata"))
        expiry_dt = datetime.strptime(expiry_str, "%d-%b-%Y").replace(
            hour=15, minute=30, second=0, microsecond=0, tzinfo=ZoneInfo("Asia/Kolkata")
        )
        # If already past, clamp to small positive to avoid div/0 in d1
        secs = max((expiry_dt - now_ist).total_seconds(), 0.0)
        return secs / (365.0 * 24.0 * 3600.0)

    def _bs_delta(self, S, K, T, r, q, sigma, opt_type="C"):
        """
        Black-Scholes with continuous dividend yield q.
        Returns spot delta as percentage (e.g., 32.45 instead of 0.3245).
        """
        if T <= 0 or sigma <= 0 or S <= 0 or K <= 0:
            return np.nan
        d1 = (math.log(S / K) + (r - q + 0.5 * sigma * sigma) * T) / (sigma * math.sqrt(T))
        if opt_type.upper() == "C":
            delta = math.exp(-q * T) * norm.cdf(d1)
        else:
            delta = math.exp(-q * T) * (norm.cdf(d1) - 1.0)
        
        # Convert to percentage format (e.g., 32.45 instead of 0.3245)
        return delta * 100

    def _estimate_q_from_parity(self, rows, S, r, T):
        """
        Estimate dividend yield q using put-call parity.
        """
        qs = []
        for _, row in rows.iterrows():
            C = row.get("CE.lastPrice", np.nan)
            P = row.get("PE.lastPrice", np.nan)
            K = row.get("strikePrice", np.nan)
            if any(pd.isna(x) for x in (C, P, K)) or S <= 0 or T <= 0:
                continue
            rhs = (C - P + K * math.exp(-r * T)) / S
            if rhs > 0:
                q = -math.log(rhs) / T
                # sanity bounds to drop crazy ticks
                if -0.05 < q < 0.20:
                    qs.append(q)
        if not qs:
            return 0.0
        return float(np.median(qs))

    def _get_nse_deltas(self, expiry_date_str):
        """
        Get delta values from NSE using Black-Scholes calculation.
        Only calculate for strikes that will be displayed in the option chain.
        """
        print("_get_nse_deltas")
        deltas = {}
        try:
            # Fetch option chain data from NSE
            df_raw, S = self._fetch_option_chain("NIFTY")
            if S is None:
                logger.log("WARNING", "Could not fetch underlying spot from NSE, using default delta values", self.ui)
                return deltas

            # Flatten CE/PE while keeping NA rows
            ce = pd.json_normalize(df_raw["CE"]).add_prefix("CE.")
            pe = pd.json_normalize(df_raw["PE"]).add_prefix("PE.")
            base = df_raw[["strikePrice", "expiryDate"]]
            df = pd.concat([base, ce, pe], axis=1)

            # Filter for the target expiry
            df = df[df["expiryDate"] == expiry_date_str].copy()
            
            if df.empty:
                logger.log("WARNING", f"No NSE data found for expiry {expiry_date_str}", self.ui)
                return deltas

            # Calculate min and max strikes based on strike_count (ONLY CALCULATE WHAT WE NEED)
            strike_count = int(self.ui.StrikeNumberQLine.text())
            min_strike = self.spot_price['rounded'] - (strike_count * 50)
            max_strike = self.spot_price['rounded'] + (strike_count * 50)
            
            # Filter df to only include strikes we will display
            df = df[(df['strikePrice'] >= min_strike) & (df['strikePrice'] <= max_strike)]
            
            if df.empty:
                logger.log("WARNING", f"No NSE data found for strikes between {min_strike} and {max_strike}", self.ui)
                return deltas

            # Time to expiry (years) at 15:30 IST
            T = self._time_to_expiry_yrs(expiry_date_str)
            
            # Use NSE per-strike IVs (in %) -> convert to decimals
            df["CE.iv"] = df.get("CE.impliedVolatility", np.nan) / 100.0
            df["PE.iv"] = df.get("PE.impliedVolatility", np.nan) / 100.0

            # Estimate dividend yield q from parity using available strikes
            r = 0.07  # 7% risk-free rate
            q_est = self._estimate_q_from_parity(df, S=S, r=r, T=T)

            # Calculate deltas ONLY for the strikes we need
            for _, row in df.iterrows():
                strike = row["strikePrice"]
                
                # CE Delta
                if not pd.isna(row["CE.iv"]):
                    ce_delta = self._bs_delta(
                        S=S, K=strike, T=T, r=r, q=q_est, 
                        sigma=row["CE.iv"], opt_type="C"
                    )
                    deltas[(strike, 'CE')] = ce_delta
                
                # PE Delta
                if not pd.isna(row["PE.iv"]):
                    pe_delta = self._bs_delta(
                        S=S, K=strike, T=T, r=r, q=q_est, 
                        sigma=row["PE.iv"], opt_type="P"
                    )
                    deltas[(strike, 'PE')] = pe_delta
                    
            logger.log("INFO", f"Calculated NSE deltas for {len(deltas)} options (filtered by strike range)", self.ui)
            
        except Exception as e:
            logger.log("ERROR", f"Failed to get NSE deltas: {str(e)}", self.ui)
        
        return deltas

    def place_order(self, symbol, action):
        """Place order with IST timestamp logging"""
        try:
            order_time = datetime.now(self.IST).strftime('%H:%M:%S IST')
            if not hasattr(self.ui, 'client_manager') or not self.ui.client_manager.clients:
                error_msg = f"No active client connections at {order_time}"
                QMessageBox.critical(self.ui, "Error", error_msg)
                logger.log("ERROR", error_msg, self.ui)
                return

            for name, client_id, client in self.ui.client_manager.clients:
                positions = client.get_positions() or []
                for pos in positions:
                    if pos.get("tsym") == symbol:
                        net_qty = int(float(pos.get("netqty", 0)))
                        if net_qty != 0:
                            side = "B" if net_qty < 0 else "S"
                            client.place_order(
                                buy_or_sell=side,
                                product_type="M",
                                exchange="NFO",
                                tradingsymbol=symbol,
                                quantity=abs(net_qty),
                                discloseqty=0,
                                price_type="MKT",
                                price=0,
                                trigger_price=0,
                                retention="DAY",
                                remarks="ManualExit"
                            )
                            msg = f"Exited {abs(net_qty)} {symbol} ({side}) for {name} at {order_time}"
                            self.ui.log_message("Exit", msg)
                            QMessageBox.information(self.ui, "Success", msg)
                            logger.log("INFO", msg, self.ui)
                            return

            token = self.symbol_to_token.get(symbol)
            if not token:
                raise ValueError(f"Invalid symbol: {symbol}")

            client = self.ui.client_manager.clients[0][2]
            client.place_order(
                buy_or_sell=action,
                product_type="M",
                exchange="NFO",
                tradingsymbol=symbol,
                quantity=75,
                discloseqty=0,
                price_type="MKT",
                price=0,
                trigger_price=0,
                retention="DAY",
                remarks="NewOrder"
            )
            msg = f"{action} order placed for {symbol} at {order_time}"
            self.ui.log_message("Order", msg)
            QMessageBox.information(self.ui, "Success", msg)
            logger.log("INFO", msg, self.ui)

        except Exception as e:
            error_time = datetime.now(self.IST).strftime('%H:%M:%S IST')
            error_msg = f"Failed to place order at {error_time}: {str(e)}"
            self.ui.log_message("OrderError", error_msg)
            QMessageBox.critical(self.ui, "Error", error_msg)
            logger.log("ERROR", error_msg, self.ui)

    def _highlight_row(self, model, row, color):
        for col in range(model.columnCount()):
            if item := model.item(row, col):
                item.setBackground(QColor(color))

    def _get_quote(self, client, token):
        quote = client.get_quotes('NFO', str(token))
        return float(quote.get('lp', 0)) if quote and quote.get('stat') == 'Ok' else 0

    def _validate_clients(self):
        return hasattr(self.ui, 'client_manager') and bool(self.ui.client_manager.clients)
        
    def _create_action_button(self, text, symbol, bg_color, hover_color):
        btn = QPushButton(text, self.ui.OptionQTableView)
        btn.setStyleSheet(f"""
            QPushButton {{
                background-color: {bg_color};
                border: 1px solid {'#2E8B57' if 'EE90' in bg_color else '#CD5C5C'};
                border-radius: 3px;
                padding: 5px;
                min-width: 50px;
                font-weight: bold;
            }}
            QPushButton:hover {{
                background-color: {hover_color};
            }}
        """)
        btn.clicked.connect(lambda: self.place_order(symbol, text[0].upper()))
        return btn
        
    def _highlight_row_columns(self, model, row, columns, color, bold=False):
        for col in columns:
            if item := model.item(row, col):
                item.setBackground(QColor(color))
                if bold:
                    font = QFont()
                    font.setBold(True)
                    item.setFont(font)
                # Force text color to white for better contrast with red background
                item.setForeground(QColor("#FFFFFF"))

    def toggle_delta_display(self, show_delta):
        """Toggle delta column display"""
        self.show_delta = show_delta
        self.load_option_chain()  # Reload to refresh the table
