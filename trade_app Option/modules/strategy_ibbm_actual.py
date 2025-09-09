import os
from datetime import datetime, time, timedelta
from PyQt5.QtCore import QTimer
from pytz import timezone
import yfinance as yf
import pandas as pd
from modules.app_logger import logger
import math

IST = timezone('Asia/Kolkata')

class ISTTimeUtils:
    """Utility class for Indian Standard Time operations"""
    @staticmethod
    def now():
        return datetime.now(IST)
    
    @staticmethod
    def current_time():
        return ISTTimeUtils.now().time()
    
    @staticmethod
    def current_date_str():
        return ISTTimeUtils.now().strftime("%Y-%m-%d")

class IBBMStrategy:
    def __init__(self, ui, client_manager):
        self.ui = ui
        self.client_manager = client_manager
        self.current_close = None
        self.current_ma12 = None
        self.log_dir = os.path.join(os.path.dirname(__file__), 'logs')
        os.makedirs(self.log_dir, exist_ok=True)

        self.current_state_file = os.path.join(
            self.log_dir,
            f"{ISTTimeUtils.current_date_str()}_ibbm_strategy_state.csv"
        )
        
        # Setup timers
        self.strategy_timer = QTimer()
        self.strategy_timer.timeout.connect(self._check_and_execute_strategy)
        self.strategy_timer.start(60000)  # Check every minute
        
        self.monitor_timer = QTimer()
        self.monitor_timer.timeout.connect(self._monitor_all)
        self.monitor_timer.start(10000)  # Check every 10 seconds
        
        logger.log("IBBM STRATEGY", "Strategy initialized - Runs at 9:45 and monitors trend/SL till 14:45 IST")
        
        # Default state
        self.state = "WAITING"  # WAITING | ACTIVE | STOPPED_OUT | COMPLETED
        self.current_trend = None
        self.positions = {
            'ce': {'symbol': None, 'token': None, 'ltp': None, 'sl': None, 'sl_hit': False, 'entry_price': None},
            'pe': {'symbol': None, 'token': None, 'ltp': None, 'sl': None, 'sl_hit': False, 'entry_price': None}
        }

        self.ui.ExecuteStrategyQPushButton.clicked.connect(self.on_execute_strategy_clicked)
        self._first_monitoring_logged = False 

        # ⬇️ Restore last known state if CSV says ACTIVE
        if os.path.exists(self.current_state_file):
            try:
                df = pd.read_csv(self.current_state_file)
                if not df.empty:
                    last = df.iloc[-1]
                    if str(last.get('status')) == "ACTIVE":
                        self.state = "ACTIVE"
                        self.current_trend = last.get("trend", None)

                        # CE leg
                        if pd.notna(last.get("ce_symbol")) and str(last.get("ce_symbol")).strip() != "":
                            self.positions['ce'].update({
                                'symbol': last.get("ce_symbol"),
                                'token': last.get("ce_token"),
                                'ltp': last.get("ce_ltp"),
                                'sl': last.get("ce_sl_price"),
                                'entry_price': last.get("ce_entry_price"),
                                'sl_hit': (last.get("ce_monitoring") == "Stopped")
                            })
                        else:
                            self.positions['ce']['sl_hit'] = True

                        # PE leg
                        if pd.notna(last.get("pe_symbol")) and str(last.get("pe_symbol")).strip() != "":
                            self.positions['pe'].update({
                                'symbol': last.get("pe_symbol"),
                                'token': last.get("pe_token"),
                                'ltp': last.get("pe_ltp"),
                                'sl': last.get("pe_sl_price"),
                                'entry_price': last.get("pe_entry_price"),
                                'sl_hit': (last.get("pe_monitoring") == "Stopped")
                            })
                        else:
                            self.positions['pe']['sl_hit'] = True

                        logger.log("IBBM STRATEGY", "Resumed monitoring from previous ACTIVE state")
            except Exception as e:
                logger.log("ERROR", f"Could not restore state from file: {e}")

 

    def on_execute_strategy_clicked(self):
        """Handler for ExecuteStrategy button click"""
        current_time = ISTTimeUtils.current_time()
        strategy_name = self.ui.StrategyNameQComboBox.currentText()
        
        if (strategy_name != "IBBM Intraday" or
            current_time < time(9, 45) or current_time > time(14, 45)):
            logger.log("IBBM STRATEGY", "Cannot execute strategy now")
            return
        
        # Check for existing positions first
        date_str = ISTTimeUtils.current_date_str()
        positions_file = os.path.join(self.log_dir, f"{date_str}_positions.csv")
        
        if os.path.exists(positions_file):
            try:
                df = pd.read_csv(positions_file)
                ibbm_positions = df[
                    (df['Strategy'] == 'IBBM Intraday') & 
                    (df['NetQty'].astype(float) < 0)
                ]
                
                if not ibbm_positions.empty:
                    logger.log("IBBM STRATEGY", "Existing IBBM positions found - Starting monitoring")
                    
                    # Set the strategy name in position manager if available
                    if hasattr(self.ui, 'position_manager'):
                        self.ui.position_manager._current_strategy = strategy_name
                    
                    # Try to validate existing positions
                    try:
                        self._validate_positions(update_prices=True)
                        self.state = "ACTIVE"
                        logger.log("IBBM STRATEGY", "Resumed monitoring existing positions")
                        return
                    except Exception as e:
                        logger.log("ERROR", f"Failed to validate existing positions: {str(e)}")
                        # Continue to normal execution if validation fails
                        
            except Exception as e:
                logger.log("ERROR", f"Error reading positions file: {str(e)}")
        
        # Only proceed if we're in WAITING state (no existing positions found)
        if self.state != "WAITING":
            logger.log("IBBM STRATEGY", "Cannot execute strategy - not in WAITING state")
            return
        
        # Set the strategy name in position manager if available
        if hasattr(self.ui, 'position_manager'):
            self.ui.position_manager._current_strategy = strategy_name
        
        logger.log("IBBM STRATEGY", "Manually executing IBBM strategy")
        self._run_strategy_cycle()

    def _check_and_execute_strategy(self):
        """Check time and execute strategy if conditions met"""
        current_time = ISTTimeUtils.current_time()
        
        # Strategy execution at 9:45
        if current_time.hour == 9 and current_time.minute == 45 and self.state == "WAITING":
            self._run_strategy_cycle()
        
        # End of day exit at 15:15
        elif current_time.hour == 15 and current_time.minute == 15 and self.state == "ACTIVE":
            self._exit_all_positions(reason="End of trading day")
        
        # Trend monitoring at XX:15/XX:45 between 10:00-14:45
        elif ((current_time.minute == 15 or current_time.minute == 45) and 
              time(9, 46) <= current_time <= time(14, 45) and 
              self.state == "ACTIVE"):
            self._monitor_trend_and_positions()

    def _monitor_all(self):
        """Monitor both SL and positions (runs every 10 seconds)"""
        if self.state != "ACTIVE":
            return
            
        self._monitor_stop_losses()
        
        # Additional check for position validation
        if not hasattr(self, '_positions_validated') and self.positions['ce']['symbol']:
            try:
                self._validate_positions(update_prices=False)
                self._positions_validated = True
            except ValueError as e:
                logger.log("ERROR", f"Position validation error: {str(e)}")
                self.state = "WAITING"  # Reset state without crashing

    def _run_strategy_cycle(self):
        """Main strategy execution cycle"""
        logger.log("IBBM STRATEGY", "=== Running Strategy Cycle ===")
        
        if not self._get_market_data() or self.state != "WAITING":
            return
            
        self.current_trend = 'up' if self.current_close > self.current_ma12 else 'down'
        logger.log("TREND", f"Market Trend: {self.current_trend.upper()} (Close: {self.current_close} vs MA12: {self.current_ma12})")
        
        if self._take_positions():
            self._monitor_trend_and_positions()

    def _get_market_data(self):
        """Fetch Nifty's current data including MA12 with enhanced error handling"""
        try:
            data = yf.download('^NSEI', period='2d', interval='30m', progress=False, auto_adjust=True)
            
            if len(data) < 12:
                logger.log("ERROR", "Insufficient data points for MA12 calculation")
                return False
                
            data['MA12'] = data['Close'].rolling(window=12).mean()
            last_row = data.iloc[-1]
            
            self.current_close = float(last_row['Close'])
            self.current_ma12 = float(last_row['MA12'])
            
            logger.log("MARKET", f"Market Data: Close={self.current_close:.2f}, MA12={self.current_ma12:.2f}")
            return True
            
        except Exception as e:
            logger.log("ERROR", f"Data fetch failed: {str(e)}")
            return False

    def _take_positions(self):
        """Execute new positions based on current trend with improved validation"""
        expiry_date = self._get_current_expiry()
        if not expiry_date:
            logger.log("ERROR", "No valid expiry date found")
            return False

        try:
            # Reset SL hit flags when taking new positions
            self.positions['ce']['sl_hit'] = False
            self.positions['pe']['sl_hit'] = False
            
            ce_data, pe_data = self._select_options(expiry_date)
            if not ce_data or not pe_data:
                logger.log("ERROR", "Could not find valid options")
                return False

            (ce_symbol, ce_token, ce_ltp), (pe_symbol, pe_token, pe_ltp) = ce_data, pe_data
            
            # CRITICAL: Set strategy name in position manager BEFORE placing orders
            if hasattr(self.ui, 'position_manager'):
                self.ui.position_manager._current_strategy = "IBBM Intraday"
                # Ensure the strategy symbols dictionary exists
                if not hasattr(self.ui.position_manager, '_strategy_symbols'):
                    self.ui.position_manager._strategy_symbols = {}
                # Pre-assign strategy to the symbols we're about to create
                self.ui.position_manager._strategy_symbols[ce_symbol] = "IBBM Intraday"
                self.ui.position_manager._strategy_symbols[pe_symbol] = "IBBM Intraday"
                logger.log("STRATEGY", f"Pre-assigned strategy for: {ce_symbol}, {pe_symbol}")

            # Place orders first
            if not self._place_order(ce_symbol, ce_token, 'SELL') or not self._place_order(pe_symbol, pe_token, 'SELL'):
                return False

            # Validate positions and get actual entry prices
            if not self._validate_positions(update_prices=True, set_symbols=(ce_symbol, pe_symbol)):
                return False

            # Calculate SL prices with buffer based on actual entry prices
            ce_sl = math.ceil(self.positions['ce']['entry_price'] * 1.20 * 20) / 20
            pe_sl = math.ceil(self.positions['pe']['entry_price'] * 1.20 * 20) / 20
            
            self.positions['ce']['sl'] = ce_sl
            self.positions['pe']['sl'] = pe_sl
            
            self.state = "ACTIVE"
            self._log_state(
                status='ACTIVE',
                comments='Positions opened',
                ce_sl_price=ce_sl,
                pe_sl_price=pe_sl
            )
            return True
            
        except Exception as e:
            logger.log("ERROR", f"Position taking failed: {str(e)}")
            return False


    def _get_position_price(self, position):
        """Get the effective price from position data"""
        buy_price = (
            float(position.get("netupldprc") or 0)
            or float(position.get("totbuyavgprc") or 0)
            or float(position.get("cfbuyavgprc") or 0)
            or float(position.get("daybuyavgprc") or 0)
        )
        sell_price = (
            float(position.get("netupldprc") or 0)
            or float(position.get("totsellavgprc") or 0)
            or float(position.get("cfsellavgprc") or 0)
            or float(position.get("daysellavgprc") or 0)
        )
        return sell_price if position.get('netqty', '0').startswith('-') else buy_price

    def _get_current_expiry(self):
        """Get current expiry date based on day of week with better date handling"""
        today = datetime.now().date()
        weekday = today.weekday()
        
        expiry_dates = []
        for i in range(self.ui.ExpiryListDropDown.count()):
            expiry_str = self.ui.ExpiryListDropDown.itemText(i)
            try:
                expiry_date = datetime.strptime(expiry_str, "%d-%b-%Y").date()
                if expiry_date >= today:  # Only consider future expiries
                    expiry_dates.append(expiry_date)
            except ValueError:
                continue
        
        if not expiry_dates:
            logger.log("ERROR", "No valid expiry dates found")
            return None
            
        expiry_dates.sort()
        
        # Current week expiry for Fri, Mon, Tue
        if weekday in [4, 0, 1]:  # Fri, Mon, Tue
            return expiry_dates[0]
        # Next week expiry for Wed, Thu
        elif len(expiry_dates) > 1:
            return expiry_dates[1]
            
        return None
        
    def _select_options(self, expiry_date):
        """Select CE/PE options with improved filtering"""
        expiry_str = expiry_date.strftime("%d-%b-%Y").upper()
        logger.log("OPTIONS", f"Selecting options for {expiry_str}")

        try:
            df = pd.read_csv("NFO_symbols.txt")
            nifty_options = df[
                (df["Instrument"] == "OPTIDX") &
                (df["Symbol"] == "NIFTY") &
                (df["Expiry"].str.strip().str.upper() == expiry_str)
            ].copy()
            
           
            if len(nifty_options) == 0:
                logger.log("ERROR", "No NIFTY options found")
                return None, None

            current_strike = round(self.current_close/100)*100
            strike_range = 1000  # ±10 strikes
            lower_strike = current_strike - strike_range
            upper_strike = current_strike + strike_range
            
            filtered_options = nifty_options[
                (nifty_options["StrikePrice"] >= lower_strike) &
                (nifty_options["StrikePrice"] <= upper_strike)
            ]
            
            valid_ce = []
            valid_pe = []
            
            for _, row in filtered_options.iterrows():
                symbol = row["TradingSymbol"]
                token = str(row["Token"])
                opt_type = row["OptionType"].strip().upper()
                
                try:
                    client = self.client_manager.clients[0][2]
                    quote = client.get_quotes('NFO', token)
                    if not quote or quote.get('stat') != 'Ok':
                        continue
                        
                    ltp = float(quote.get('lp', 0))
                    if not 70 <= ltp <= 100:
                        continue
                        
                    if opt_type == "CE":
                        valid_ce.append((symbol, token, ltp))
                    else:
                        valid_pe.append((symbol, token, ltp))
                except Exception as e:
                    logger.log("WARNING", f"Failed to get quote for {symbol}: {str(e)}")
                    continue

            if not valid_ce or not valid_pe:
                logger.log("WARNING", "No valid options in 70-100 premium range")
                return None, None
                
            # Select options with highest premium
            ce_selected = max(valid_ce, key=lambda x: x[2])
            pe_selected = max(valid_pe, key=lambda x: x[2])
                
            logger.log("OPTIONS", f"Selected CE: {ce_selected[0]}, PE: {pe_selected[0]}")
            return ce_selected, pe_selected

        except Exception as e:
            logger.log("ERROR", f"Option selection failed: {str(e)}")
            return None, None

    def _monitor_trend_and_positions(self):
        """Monitor for trend changes with position management"""
        if not self._get_market_data():
            return

        current_time = ISTTimeUtils.current_time()
        current_trend = 'up' if self.current_close > self.current_ma12 else 'down'
        
        # Log state at XX:15 and XX:45 between 10:00-15:15
        if ((current_time.minute == 15 or current_time.minute == 45) and 
            time(10, 0) <= current_time <= time(15, 15) and 
            current_time.second < 10):  # Log once per time window
            self._log_state(
                status=self.state,
                comments=f"Scheduled monitoring at {current_time.strftime('%H:%M')}",
                ce_sl_price=self.positions['ce']['sl'],
                pe_sl_price=self.positions['pe']['sl'],
                trend=current_trend
            )
        
        # Check for trend change
        if current_trend != self.current_trend:
            logger.log("TREND", f"Trend changed from {self.current_trend} to {current_trend}")
            self._exit_all_positions(reason="Trend reversal")
            self.state = "WAITING"
            self._log_state(
                status=self.state,
                comments=f"Trend changed to {current_trend}",
                trend=current_trend
            )
            # Re-enter positions if during trading hours
            if time(9, 45) <= current_time <= time(14, 45):
                self._run_strategy_cycle()
        
        # Log first monitoring check
        elif not self._first_monitoring_logged:
            self._log_state(
                status=self.state,
                comments="First monitoring check",
                ce_sl_price=self.positions['ce']['sl'],
                pe_sl_price=self.positions['pe']['sl'],
                trend=current_trend
            )
            self._first_monitoring_logged = True

    def _monitor_stop_losses(self):
        """Monitor active positions for stop losses with better validation"""
        try:
            # Skip if no active positions
            if not self.positions['ce']['symbol'] and not self.positions['pe']['symbol']:
                return

            # Get current LTPs for both positions
            ce_ltp = self._get_option_ltp(self.positions['ce']['symbol'])
            pe_ltp = self._get_option_ltp(self.positions['pe']['symbol'])
            
            # Update LTPs in positions dictionary
            self.positions['ce']['ltp'] = ce_ltp
            self.positions['pe']['ltp'] = pe_ltp
            
            # Check if SL prices are set for current positions
            if self.positions['ce']['sl'] is None or self.positions['pe']['sl'] is None:
                logger.log("WARNING", "SL prices not set for current positions")
                return
            
            # Check CE position for SL hit
            if (self.positions['ce']['symbol'] and 
                not self.positions['ce']['sl_hit'] and 
                ce_ltp >= self.positions['ce']['sl']):
                self._exit_position('ce', ce_ltp)
            
            # Check PE position for SL hit
            if (self.positions['pe']['symbol'] and 
                not self.positions['pe']['sl_hit'] and 
                pe_ltp >= self.positions['pe']['sl']):
                self._exit_position('pe', pe_ltp)
            
            # Check if all positions are closed
            if not (self.positions['ce']['symbol'] or self.positions['pe']['symbol']):
                self.state = "STOPPED_OUT"
                self._log_state(
                    status=self.state,
                    comments="All positions closed from SL"
                )

        except Exception as e:
            logger.log("ERROR", f"SL monitoring failed: {str(e)}")

    def _exit_position(self, opt_type, ltp):
        """Exit a single position (CE or PE) with better validation"""
        pos = self.positions[opt_type]
        if not pos['symbol']:
            return

        try:
            if self._place_order(pos['symbol'], pos['token'], 'BUY'):
                logger.log("TRADE", f"{opt_type.upper()} SL Hit at {ltp:.2f}")
                self.positions[opt_type] = {'symbol': None, 'token': None, 'ltp': None, 'sl_hit': True}
                self._log_state(
                    status="ACTIVE",
                    comments=f"{opt_type.upper()} SL Hit at {ltp:.2f}",
                    **{f"{opt_type}_monitoring": 'Stopped'}
                )
            else:
                logger.log("ERROR", f"Failed to exit {opt_type} position")
        except Exception as e:
            logger.log("ERROR", f"Error exiting {opt_type} position: {str(e)}")

    def _exit_all_positions(self, reason=""):
        """Close all active positions with better error handling"""
        logger.log("TRADE", f"Closing all positions - {reason}")
        
        all_closed = True
        
        for opt_type in ['ce', 'pe']:
            if self.positions[opt_type]['symbol']:
                try:
                    if not self._place_order(self.positions[opt_type]['symbol'], 
                                        self.positions[opt_type]['token'], 
                                        'BUY'):
                        all_closed = False
                        logger.log("ERROR", f"Failed to close {opt_type} position")
                    else:
                        # Reset the specific position while preserving other fields
                        self.positions[opt_type] = {
                            'symbol': None, 
                            'token': None, 
                            'ltp': None, 
                            'sl': None, 
                            'sl_hit': False, 
                            'entry_price': None
                        }
                except Exception as e:
                    all_closed = False
                    logger.log("ERROR", f"Error closing {opt_type} position: {str(e)}")
        
        if all_closed:
            self.state = "COMPLETED" if reason == "End of trading day" else "STOPPED_OUT"
            logger.log("TRADE", f"All positions successfully closed: {reason}")
            self._log_state(
                status=self.state,
                comments=f"Exited all positions: {reason}"
            )

    def _place_order(self, symbol, token, action):
        """Place a single order (BUY or SELL) with improved error handling"""
        if not symbol or not token:
            logger.log("ERROR", "Invalid symbol or token for order placement")
            return False

        try:
            client = self.client_manager.clients[0][2]
            
            if action == "BUY":
                positions = client.get_positions() or []
                for pos in positions:
                    if pos.get('tsym') == symbol and int(pos.get('netqty', 0)) < 0:
                        qty = abs(int(pos.get('netqty', 0)))
                        client.place_order(
                            buy_or_sell="B",
                            product_type="M",
                            exchange="NFO",
                            tradingsymbol=symbol,
                            quantity=qty,
                            discloseqty=0,
                            price_type="MKT",
                            price=0,
                            trigger_price=0,
                            retention="DAY",
                            remarks="IBBM"
                        )
                        return True
                logger.log("ERROR", f"No open position found for {symbol}")
                return False
                
            elif action == "SELL":
                client.place_order(
                    buy_or_sell="S",
                    product_type="M",
                    exchange="NFO",
                    tradingsymbol=symbol,
                    quantity=75,
                    discloseqty=0,
                    price_type="MKT",
                    price=0,
                    trigger_price=0,
                    retention="DAY",
                    remarks="IBBM"
                )
                return True
            else:
                logger.log("ERROR", f"Invalid order action: {action}")
                return False
                
        except Exception as e:
            logger.log("ERROR", f"Order placement failed for {symbol}: {str(e)}")
            return False

    def _get_option_ltp(self, symbol):
        """Get last traded price for an option with better error handling"""
        if not symbol:
            return 0
            
        try:
            client = self.client_manager.clients[0][2]
            token = next((p['token'] for p in self.positions.values() if p.get('symbol') == symbol), None)
            if not token:
                logger.log("WARNING", f"No token found for {symbol}")
                return 0
                
            quote = client.get_quotes('NFO', token)
            if not quote or quote.get('stat') != 'Ok':
                logger.log("WARNING", f"Invalid quote for {symbol}")
                return 0
                
            return float(quote.get('lp', 0))
        except Exception as e:
            logger.log("ERROR", f"Failed to get LTP for {symbol}: {str(e)}")
            return 0

    def _log_state(self, status, **kwargs):
        """Log strategy state with all relevant details and better error handling"""
        try:
            new_state = {
                'strategy': 'IBBM Intraday',
                'status': status,
                'timestamp': ISTTimeUtils.now().strftime("%Y-%m-%d %H:%M:%S"),
                'ce_token': self.positions['ce'].get('token'),
                'pe_token': self.positions['pe'].get('token'),
                'nifty_close': self.current_close,
                'nifty_ma12': self.current_ma12,
                'ce_symbol': self.positions['ce'].get('symbol'),
                'pe_symbol': self.positions['pe'].get('symbol'),
                'ce_ltp': self.positions['ce'].get('ltp'),
                'pe_ltp': self.positions['pe'].get('ltp'),
                'ce_entry_price': self.positions['ce'].get('entry_price'),
                'pe_entry_price': self.positions['pe'].get('entry_price'),
                'trend': self.current_trend,
                'comments': kwargs.get('comments', ''),
                'ce_sl_price': kwargs.get('ce_sl_price', self.positions['ce'].get('sl', 0)),
                'pe_sl_price': kwargs.get('pe_sl_price', self.positions['pe'].get('sl', 0)),
                'ce_monitoring': kwargs.get('ce_monitoring', 'Active'),
                'pe_monitoring': kwargs.get('pe_monitoring', 'Active')
            }
            
            file_path = os.path.join(self.log_dir, f"{ISTTimeUtils.current_date_str()}_ibbm_strategy_state.csv")
            
            if os.path.exists(file_path):
                try:
                    df = pd.read_csv(file_path)
                except Exception:
                    df = pd.DataFrame(columns=list(new_state.keys()))
            else:
                df = pd.DataFrame(columns=list(new_state.keys()))
                
            df = pd.concat([df, pd.DataFrame([new_state])], ignore_index=True)
            df.to_csv(file_path, index=False)
            
        except Exception as e:
            logger.log("ERROR", f"Failed to log state: {str(e)}")
            
    def _validate_positions(self, update_prices=False, set_symbols=None):
        """
        Validate positions exist in position book with options to:
        - update entry prices
        - set new symbols
        
        Args:
            update_prices (bool): Whether to update entry prices from position data
            set_symbols (tuple): Optional (ce_symbol, pe_symbol) to set before validating
        """
        try:
            # Set new symbols if provided
            if set_symbols:
                ce_symbol, pe_symbol = set_symbols
                self.positions['ce']['symbol'] = ce_symbol
                self.positions['pe']['symbol'] = pe_symbol

            client = self.client_manager.clients[0][2]
            positions = client.get_positions() or []
            
            ce_found = False
            pe_found = False
            
            for pos in positions:
                tsym = pos.get('tsym', '')
                if tsym == self.positions['ce']['symbol']:
                    ce_found = True
                    if update_prices:
                        self.positions['ce']['token'] = pos.get('token')
                        self.positions['ce']['entry_price'] = self._get_position_price(pos)
                elif tsym == self.positions['pe']['symbol']:
                    pe_found = True
                    if update_prices:
                        self.positions['pe']['token'] = pos.get('token')
                        self.positions['pe']['entry_price'] = self._get_position_price(pos)
            
            if not ce_found or not pe_found:
                error_msg = "Missing positions: " + \
                           ("" if ce_found else "CE ") + \
                           ("" if pe_found else "PE ")
                           
                logger.log("ERROR", error_msg)
                self._exit_all_positions(reason="Position validation failed")
                self.state = "WAITING"
                raise ValueError(error_msg)
                
            logger.log("VALIDATION", "Positions validated successfully")
            return True
            
        except Exception as e:
            logger.log("ERROR", f"Position validation failed: {str(e)}")
            self._exit_all_positions(reason="Position validation error")
            self.state = "WAITING"
            raise      
                  