# strategy_ibbm.py - Updated with proper trailing SL logic

import os
from datetime import datetime, time
from PyQt5.QtCore import QTimer
from pytz import timezone
import yfinance as yf
import pandas as pd
from modules.app_logger import logger
import math
from functools import wraps
from typing import Optional, Dict, Any, Tuple

IST = timezone('Asia/Kolkata')

# ---------------------- Utility Decorators ----------------------
def safe_log(context: str):
    """Decorator to log errors gracefully without crashing."""
    def decorator(func):
        @wraps(func)
        def wrapper(*args, **kwargs):
            try:
                return func(*args, **kwargs)
            except Exception as e:
                logger.log("ERROR", f"{context}: {str(e)}")
                return None
        return wrapper
    return decorator

# ---------------------- Time Utils ----------------------
class ISTTimeUtils:
    """Utility class for Indian Standard Time operations"""
    @staticmethod
    def now() -> datetime:
        return datetime.now(IST)
    
    @staticmethod
    def current_time() -> time:
        return ISTTimeUtils.now().time()
    
    @staticmethod
    def current_date_str() -> str:
        return ISTTimeUtils.now().strftime("%Y-%m-%d")

# ---------------------- Strategy ----------------------
class IBBMStrategy:
    # ===================== CONFIGURATION CONSTANTS =====================
    STRATEGY_NAME = "IBBM Intraday"
    TRADING_START_TIME = time(9, 45)
    TRADING_END_TIME = time(14, 45)
    EOD_EXIT_TIME = time(15, 15)

    # Entry time pattern (15/45 minutes with ±1 minute tolerance)
    ENTRY_MINUTES = [14, 15, 16, 44, 45, 46]
    MONITORING_MINUTES = [15, 45]

    # Monitoring time windows
    TREND_MONITORING_START = time(9, 46)  # Start monitoring 1 minute after trading starts
    TREND_MONITORING_END = time(14, 45)   # End monitoring at trading end time

    # Timer intervals
    STRATEGY_CHECK_INTERVAL = 60000  # 1 minute in milliseconds
    MONITORING_INTERVAL = 10000      # 10 seconds in milliseconds
    # ===================== END CONFIGURATION CONSTANTS =====================
    
    # Option selection parameters
    STRIKE_RANGE = 1000  # +/- around ATM
    MIN_PREMIUM = 70
    MAX_PREMIUM = 100
    
    # Stop loss parameters - UPDATED WITH TRAILING SL LOGIC
    INITIAL_SL_MULTIPLIER = 1.20  # 20% SL
    SL_ROUNDING_FACTOR = 20       # Round to nearest 0.05
    TRAILING_SL_STEPS = [0.90, 0.80, 0.70, 0.60, 0.50]  # 10%, 20%, 30%, 40%, 50% profit steps
    
    # Hedge parameters
    HEDGE_PRICE_RANGE = (5, 15)   # Price range for hedge positions
    HEDGE_MAX_SEARCH_DISTANCE = 1000  # Max points to search for hedge strikes
    
    # Market data parameters
    YFINANCE_SYMBOL = '^NSEI'
    DATA_PERIOD = '2d'
    DATA_INTERVAL = '30m'
    MA_WINDOW = 12
    # ===================== END CONFIGURATION CONSTANTS =====================
    
    def __init__(self, ui, client_manager):
        self.ui = ui
        self.client_manager = client_manager
        self.current_close: Optional[float] = None
        self.current_ma12: Optional[float] = None
        self.current_trend: Optional[str] = None

        self.log_dir = os.path.join(os.path.dirname(__file__), 'logs')
        os.makedirs(self.log_dir, exist_ok=True)

        self.current_state_file = os.path.join(
            self.log_dir, f"{ISTTimeUtils.current_date_str()}_ibbm_strategy_state.csv"
        )

        # Setup timers
        self.strategy_timer = QTimer()
        self.strategy_timer.timeout.connect(self._check_and_execute_strategy)
        self.strategy_timer.start(self.STRATEGY_CHECK_INTERVAL)

        self.monitor_timer = QTimer()
        self.monitor_timer.timeout.connect(self._monitor_all)
        self.monitor_timer.start(self.MONITORING_INTERVAL)

        logger.log("IBBM STRATEGY", f"Strategy initialized - Runs at {self.TRADING_START_TIME.strftime('%H:%M')} and monitors trend/SL till {self.TRADING_END_TIME.strftime('%H:%M')} IST")

        # WAITING | VIRTUAL_ACTIVE | ACTIVE | STOPPED_OUT | COMPLETED
        self.state = "WAITING"
        self.positions: Dict[str, Dict[str, Any]] = {
            'ce': self._empty_position(),
            'pe': self._empty_position()
        }
        
        # Store hedge positions
        self.hedge_positions: Dict[str, Dict[str, Any]] = {
            'ce': self._empty_position(),
            'pe': self._empty_position()
        }

        self.ui.ExecuteStrategyQPushButton.clicked.connect(self.on_execute_strategy_clicked)
        self._first_monitoring_logged = False 

    # ---------------------- Helpers ----------------------
    def _empty_position(self) -> Dict[str, Any]:
        return {
            'symbol': None, 'token': None, 'ltp': None,
            'sl': None, 'sl_hit': False, 'entry_price': None,
            'max_profit_price': None, 'trailing_step': 0
        }

    def _reset_all_positions(self):
        self.positions = {'ce': self._empty_position(), 'pe': self._empty_position()}
        self.hedge_positions = {'ce': self._empty_position(), 'pe': self._empty_position()}

    # ---------------------- Strategy Execution ----------------------
    def on_execute_strategy_clicked(self):
        current_time = ISTTimeUtils.current_time()
        strategy_name = self.ui.StrategyNameQComboBox.currentText()
        
        if (strategy_name != self.STRATEGY_NAME or
            current_time < self.TRADING_START_TIME or current_time > self.TRADING_END_TIME):
            logger.log("IBBM STRATEGY", f"Strategy can only run between {self.TRADING_START_TIME.strftime('%H:%M')} and {self.TRADING_END_TIME.strftime('%H:%M')}")
            return

        # Check if it's a valid entry time (15/45 minute pattern)
        if current_time.minute not in self.ENTRY_MINUTES:
            logger.log("IBBM STRATEGY", "Strategy can only be executed at XX:15 or XX:45")
            return

        date_str = ISTTimeUtils.current_date_str()
        positions_file = os.path.join(self.log_dir, f"{date_str}_positions.csv")

        if os.path.exists(positions_file):
            try:
                df = pd.read_csv(positions_file)
                ibbm_positions = df[
                    (df['Strategy'] == self.STRATEGY_NAME) & 
                    (df['NetQty'].astype(float) < 0)
                ]

                if not ibbm_positions.empty:
                    logger.log("IBBM STRATEGY", "Existing IBBM positions found - Starting monitoring")
                    if hasattr(self.ui, 'position_manager'):
                        self.ui.position_manager._current_strategy = strategy_name
                    try:
                        self._validate_positions(update_prices=True)
                        self.state = "ACTIVE"
                        logger.log("IBBM STRATEGY", "Resumed monitoring existing positions")
                        return
                    except Exception as e:
                        logger.log("ERROR", f"Failed to validate existing positions: {str(e)}")
            except Exception as e:
                logger.log("ERROR", f"Error reading positions file: {str(e)}")

        if self.state != "WAITING":
            logger.log("IBBM STRATEGY", "Cannot execute strategy - not in WAITING state")
            return

        if hasattr(self.ui, 'position_manager'):
            self.ui.position_manager._current_strategy = strategy_name

        logger.log("IBBM STRATEGY", "Manually executing IBBM strategy")
        self._run_strategy_cycle()

    def _check_and_execute_strategy(self):
        current_time = ISTTimeUtils.current_time()

        # 1. End of day exit logic
        if (current_time.hour == self.EOD_EXIT_TIME.hour and 
            current_time.minute == self.EOD_EXIT_TIME.minute and 
            self.state == "ACTIVE"):
            self._exit_all_positions(reason="End of trading day")
            return

        # 2. Regular monitoring for active positions
        if ((current_time.minute in self.MONITORING_MINUTES) and 
            self.TREND_MONITORING_START <= current_time <= self.TREND_MONITORING_END and 
            self.state == "ACTIVE"):
            self._monitor_trend_and_positions()

        # 3. Strategy entry logic
        if (self.TRADING_START_TIME <= current_time <= self.TRADING_END_TIME and 
            self.state == "WAITING"):
            if current_time.minute in self.ENTRY_MINUTES:
                state_file = os.path.join(self.log_dir, f"{ISTTimeUtils.current_date_str()}_ibbm_strategy_state.csv")
                
                if os.path.exists(state_file):
                    try:
                        df = pd.read_csv(state_file)
                        if len(df) > 0:
                            last_state = df.iloc[-1]
                            
                            if last_state['status'] in ['COMPLETED', 'STOPPED_OUT']:
                                logger.log("IBBM STRATEGY", "Strategy already completed for today - waiting for tomorrow")
                                return
                                
                            if last_state['status'] in ['VIRTUAL_ACTIVE', 'ACTIVE']:
                                logger.log("IBBM STRATEGY", "Resuming monitoring of existing positions after restart")
                                self._recover_state_from_file()
                                return
                    except Exception as e:
                        logger.log("ERROR", f"Error reading state file: {str(e)}")
                
                logger.log("IBBM STRATEGY", "=== Running Strategy Cycle (Restart) ===")
                self._run_strategy_cycle()

    def _monitor_all(self):
        current_time = ISTTimeUtils.current_time()
        if not (self.TRADING_START_TIME <= current_time <= self.TRADING_END_TIME):
            return
            
        if self.state not in ["VIRTUAL_ACTIVE", "ACTIVE"]:
            return
        if self.state not in ["VIRTUAL_ACTIVE", "ACTIVE"]:
            return
        
        self._check_manual_exits()
        
        if self.state == "COMPLETED":
            return
        
        self._monitor_stop_losses()
        
        if self.state == "ACTIVE" and not hasattr(self, '_positions_validated') and self.positions['ce']['symbol']:
            try:
                self._validate_positions(update_prices=False)
                self._positions_validated = True
            except ValueError as e:
                logger.log("ERROR", f"Position validation error: {str(e)}")
                self.state = "WAITING"

    def _run_strategy_cycle(self):
        logger.log("IBBM STRATEGY", "=== Running Strategy Cycle ===")
        
        if not self._get_market_data():
            return
        
        if self.state == "WAITING":
            if not self._take_positions():
                return
        elif self.state in ["VIRTUAL_ACTIVE", "ACTIVE"]:
            logger.log("IBBM STRATEGY", f"Resuming strategy in {self.state} state")
        
        self._monitor_trend_and_positions()

    # ---------------------- Market Data ----------------------
    @safe_log("Data fetch failed")
    def _get_market_data(self) -> bool:
        data = yf.download(self.YFINANCE_SYMBOL, period=self.DATA_PERIOD, 
                          interval=self.DATA_INTERVAL, progress=False, auto_adjust=True)
        if len(data) < self.MA_WINDOW:
            logger.log("ERROR", f"Insufficient data points for MA{self.MA_WINDOW} calculation")
            return False
        data[f'MA{self.MA_WINDOW}'] = data['Close'].rolling(window=self.MA_WINDOW).mean()
        last_row = data.iloc[-1]
        self.current_close = last_row['Close'].values[0]
        self.current_ma12 = last_row[f'MA{self.MA_WINDOW}'].values[0]
        self.current_trend = 'up' if self.current_close > self.current_ma12 else 'down'
        logger.log("MARKET", f"Close={self.current_close:.2f}, MA{self.MA_WINDOW}={self.current_ma12:.2f}, Trend={self.current_trend.upper()}")
        return True

    # ---------------------- Entry Logic ----------------------
    def _take_positions(self) -> bool:
        """Take initial positions virtually at 9:45"""
        expiry_date = self._get_current_expiry()
        if not expiry_date:
            logger.log("ERROR", "No valid expiry date found")
            return False
        
        try:
            ce_data, pe_data = self._select_options(expiry_date)
            if not ce_data or not pe_data:
                logger.log("ERROR", "Could not find valid options")
                return False
            
            (ce_symbol, ce_token, ce_ltp), (pe_symbol, pe_token, pe_ltp) = ce_data, pe_data
            
            for leg, sym, tok, ltp in [("ce", ce_symbol, ce_token, ce_ltp), ("pe", pe_symbol, pe_token, pe_ltp)]:
                initial_sl = math.ceil(ltp * self.INITIAL_SL_MULTIPLIER * self.SL_ROUNDING_FACTOR) / self.SL_ROUNDING_FACTOR
                self.positions[leg].update({
                    'symbol': sym,
                    'token': tok,
                    'entry_price': ltp,
                    'ltp': ltp,
                    'initial_sl': initial_sl,
                    'current_sl': initial_sl,
                    'sl_hit': False,
                    'max_profit_price': ltp,
                    'trailing_step': 0
                })
            
            self.state = "VIRTUAL_ACTIVE"
            ce_sl = self.positions['ce']['current_sl']
            pe_sl = self.positions['pe']['current_sl']
            
            self._log_state(
                status='VIRTUAL_ACTIVE',
                comments='Virtual positions opened',
                ce_sl_price=ce_sl,
                pe_sl_price=pe_sl
            )
            
            logger.log("IBBM STRATEGY", f"Virtual CE={ce_symbol} (SL={ce_sl:.2f}), PE={pe_symbol} (SL={pe_sl:.2f}) opened")
            return True
            
        except Exception as e:
            logger.log("ERROR", f"Virtual position setup failed: {str(e)}")
            return False

    def _find_hedge_strike_directional(self, main_strike, option_type, expiry_date_str):
        """Find hedge strike by searching directionally from main strike"""
        try:
            if not os.path.exists("NFO_symbols.txt"):
                logger.log("ERROR", "NFO_symbols.txt file not found")
                return None, None
            
            df = pd.read_csv("NFO_symbols.txt")
            
            df = df[
                (df["Instrument"].str.strip() == "OPTIDX") & 
                (df["Symbol"].str.strip() == "NIFTY") & 
                (df["Expiry"].str.strip().str.upper() == expiry_date_str)
            ]
            
            if df.empty:
                logger.log("ERROR", f"No NIFTY options found for expiry {expiry_date_str}")
                return None, None
            
            all_strikes = df[df['OptionType'] == option_type]['StrikePrice'].unique()
            all_strikes = sorted(all_strikes)
            
            if option_type == 'CE':
                search_strikes = [s for s in all_strikes if s > main_strike]
                search_strikes.sort()
                search_direction = "upward"
            else:
                search_strikes = [s for s in all_strikes if s < main_strike]
                search_strikes.sort(reverse=True)
                search_direction = "downward"
            
            logger.log("HEDGE", f"Searching {search_direction} from {main_strike} for {option_type} hedge")
            
            search_strikes = [s for s in search_strikes if abs(s - main_strike) <= self.HEDGE_MAX_SEARCH_DISTANCE]
            
            best_strike = None
            best_ltp = float('inf')
            
            for strike in search_strikes:
                option_data = df[(df['StrikePrice'] == strike) & (df['OptionType'] == option_type)]
                if not option_data.empty:
                    symbol = option_data.iloc[0]['TradingSymbol']
                    token = option_data.iloc[0]['Token']
                    ltp = self._get_option_ltp(symbol)
                    
                    if self.HEDGE_PRICE_RANGE[0] <= ltp <= self.HEDGE_PRICE_RANGE[1]:
                        if ltp < best_ltp:
                            best_ltp = ltp
                            best_strike = strike
                            logger.log("DEBUG", f"Found better {option_type} hedge strike: {strike} @ {ltp}")
                    else:
                        logger.log("DEBUG", f"Strike {strike} {option_type}: {ltp} (outside range)")
            
            if best_strike:
                logger.log("HEDGE", f"Selected {option_type} hedge strike: {best_strike} @ {best_ltp} (lowest price)")
                return best_strike, best_ltp
            else:
                logger.log("WARNING", f"No {option_type} hedge strike found in price range {self.HEDGE_PRICE_RANGE}")
                return None, None
            
        except Exception as e:
            logger.log("ERROR", f"Error finding {option_type} hedge strike: {str(e)}")
            return None, None

    def _get_option_symbol_from_chain(self, strike, option_type, expiry_date_str):
        """Get the correct trading symbol from option chain"""
        try:
            if not os.path.exists("NFO_symbols.txt"):
                logger.log("ERROR", "NFO_symbols.txt file not found")
                return None, None
            
            df = pd.read_csv("NFO_symbols.txt")
            
            strike_float = float(strike)
            
            option_data = df[
                (df['StrikePrice'] == strike_float) & 
                (df['OptionType'] == option_type) &
                (df["Instrument"].str.strip() == "OPTIDX") & 
                (df["Symbol"].str.strip() == "NIFTY") & 
                (df["Expiry"].str.strip().str.upper() == expiry_date_str)
            ]
            
            if not option_data.empty:
                symbol = option_data.iloc[0]['TradingSymbol']
                token = option_data.iloc[0]['Token']
                return symbol, token
            
            return None, None
            
        except Exception as e:
            logger.log("ERROR", f"Error getting symbol from chain: {str(e)}")
            return None, None

    def _get_current_expiry(self):
        """Get current or next week expiry based on today and dropdown list"""
        today = datetime.now().date()
        expiry_dates = []
        for i in range(self.ui.ExpiryListDropDown.count()):
            expiry_str = self.ui.ExpiryListDropDown.itemText(i)
            try:
                expiry_date = datetime.strptime(expiry_str, "%d-%b-%Y").date()
                if expiry_date >= today:
                    expiry_dates.append(expiry_date)
            except ValueError:
                continue
        if not expiry_dates:
            logger.log("ERROR", "No valid expiry dates found")
            return None
        expiry_dates.sort()
        weekday = today.weekday()
        
        if weekday in [2, 3]:
            return expiry_dates[0]
        else:
            if len(expiry_dates) > 1:
                return expiry_dates[1]
            else:
                logger.log("WARNING", "No next week expiry available, using current week")
                return expiry_dates[0]

    # ---------------------- Option Selection ----------------------
    @safe_log("Option selection failed")
    def _select_options(self, expiry_date) -> Tuple[Optional[tuple], Optional[tuple]]:
        expiry_str = expiry_date.strftime("%d-%b-%Y").upper()
        logger.log("OPTIONS", f"Selecting options for {expiry_str}")
        
        try:
            df = pd.read_csv("NFO_symbols.txt")
            nifty_options = df[(df["Instrument"] == "OPTIDX") & (df["Symbol"] == "NIFTY") & (df["Expiry"].str.strip().str.upper() == expiry_str)].copy()
            
            if len(nifty_options) == 0:
                logger.log("ERROR", "No NIFTY options found")
                return None, None
            
            current_strike = round(self.current_close/100)*100
            lower_strike = current_strike - self.STRIKE_RANGE
            upper_strike = current_strike + self.STRIKE_RANGE
            
            filtered_options = nifty_options[(nifty_options["StrikePrice"] >= lower_strike) & (nifty_options["StrikePrice"] <= upper_strike)]
            valid_ce, valid_pe = [], []
            
            for _, row in filtered_options.iterrows():
                symbol, token, opt_type = row["TradingSymbol"], str(row["Token"]), row["OptionType"].strip().upper()
                try:
                    # FIX: Use the token directly instead of relying on positions lookup
                    client = self.client_manager.clients[0][2]
                    quote = client.get_quotes('NFO', token)
                    if not quote or quote.get('stat') != 'Ok':
                        continue
                        
                    ltp = float(quote.get('lp', 0))
                    if not self.MIN_PREMIUM <= ltp <= self.MAX_PREMIUM:
                        continue
                        
                    (valid_ce if opt_type == "CE" else valid_pe).append((symbol, token, ltp))
                except Exception as e:
                    logger.log("WARNING", f"Failed to get quote for {symbol}: {str(e)}")
                    continue
            
            if not valid_ce or not valid_pe:
                logger.log("WARNING", f"No valid options in {self.MIN_PREMIUM}-{self.MAX_PREMIUM} premium range")
                return None, None
            
            ce_selected = max(valid_ce, key=lambda x: x[2])
            pe_selected = max(valid_pe, key=lambda x: x[2])
            logger.log("OPTIONS", f"Selected CE: {ce_selected[0]} @ {ce_selected[2]:.2f}, PE: {pe_selected[0]} @ {pe_selected[2]:.2f}")
            return ce_selected, pe_selected
            
        except Exception as e:
            logger.log("ERROR", f"Option selection failed: {str(e)}")
            return None, None

    # ---------------------- Monitoring ----------------------
    def _monitor_trend_and_positions(self):
        if not self._get_market_data():
            return
        current_time = ISTTimeUtils.current_time()
        current_trend = 'up' if self.current_close > self.current_ma12 else 'down'
        if ((current_time.minute in self.MONITORING_MINUTES) and 
            time(10, 0) <= current_time <= time(15, 15) and current_time.second < 10):
            self._log_state(
                status=self.state,
                comments=f"Scheduled monitoring at {current_time.strftime('%H:%M')}",
                ce_sl_price=self.positions['ce'].get('current_sl'),
                pe_sl_price=self.positions['pe'].get('current_sl'),
                trend=current_trend
            )
        if current_trend != self.current_trend:
            logger.log("TREND", f"Trend changed from {self.current_trend} to {current_trend}")
            self._exit_all_positions(reason="Trend reversal")
            self.state = "WAITING"
            self._log_state(status=self.state, comments=f"Trend changed to {current_trend}", trend=current_trend)
            if self.TRADING_START_TIME <= current_time <= self.TRADING_END_TIME:
                self._run_strategy_cycle()
        elif not self._first_monitoring_logged:
            self._log_state(
                status=self.state,
                comments="First monitoring check",
                ce_sl_price=self.positions['ce'].get('current_sl'),
                pe_sl_price=self.positions['pe'].get('current_sl'),
                trend=current_trend
            )
            self._first_monitoring_logged = True

    # ---------------------- SL / Exit / Entry ----------------------
    def _monitor_stop_losses(self):
        try:
            if self.state not in ["VIRTUAL_ACTIVE", "ACTIVE"]:
                return
            
            for leg in ["ce", "pe"]:
                pos = self.positions[leg]
                if not pos["symbol"]:
                    continue
                
                ltp = self._get_option_ltp(pos["symbol"])
                if ltp:
                    pos["ltp"] = ltp
                
                # Update max profit price for trailing SL
                if (self.state == "ACTIVE" and leg in self.positions and 
                    pos.get('entry_price') is not None):
                    if ltp < pos.get('max_profit_price', float('inf')):
                        pos['max_profit_price'] = ltp
                        self._update_trailing_sl(leg, ltp)
                
                # Virtual -> Real transition
                if self.state == "VIRTUAL_ACTIVE" and not pos["sl_hit"] and ltp >= (pos.get("current_sl", 0) or 0):
                    logger.log("VIRTUAL", f"{leg.upper()} virtual SL hit at {ltp}. Taking real opposite leg...")
                    opposite_leg = "pe" if leg == "ce" else "ce"
                    self._enter_real_leg(opposite_leg)
                    return
                
                # Active stop loss
                if (self.state == "ACTIVE" and not pos["sl_hit"] and 
                    ltp >= (pos.get('current_sl', float('inf')) or float('inf'))):
                    self._exit_position(leg, ltp)
            
            if self.state == "ACTIVE" and not (self.positions['ce']['symbol'] or self.positions['pe']['symbol']):
                self.state = "STOPPED_OUT"
                self._log_state(status=self.state, comments="All SELL positions closed from SL")
                
        except Exception as e:
            logger.log("ERROR", f"SL monitoring failed: {str(e)}")

    def _exit_position(self, leg: str, ltp: float):
        """Exit only SELL positions, keep hedge positions alive"""
        pos = self.positions[leg]
        if not pos['symbol']:
            return
        try:
            if self._place_order(pos['symbol'], pos['token'], 'BUY'):
                logger.log("TRADE", f"{leg.upper()} SL Hit at {ltp:.2f}")
                self.positions[leg] = self._empty_position()
                self._log_state(
                    status="ACTIVE",
                    comments=f"{leg.upper()} SL Hit at {ltp:.2f}",
                    **{f"{leg}_monitoring": 'Stopped'}
                )
            else:
                logger.log("ERROR", f"Failed to exit {leg} position")
        except Exception as e:
            logger.log("ERROR", f"Error exiting {leg} position: {str(e)}")

    def _exit_all_positions(self, reason: str = ""):
        """Exit all positions including hedge positions at market end"""
        try:
            client = self.client_manager.clients[0][2]
            broker_positions = client.get_positions()
            
            # Handle different response formats
            if isinstance(broker_positions, dict) and 'data' in broker_positions:
                broker_positions_data = broker_positions.get('data', [])
            elif isinstance(broker_positions, list):
                broker_positions_data = broker_positions  # Direct list response
            else:
                broker_positions_data = []
        except Exception as e:
            logger.log("ERROR", f"Failed to get broker positions: {str(e)}")
            broker_positions_data = []
        
        for leg in ['ce', 'pe']:
            pos = self.positions[leg]
            if not pos['symbol']:
                continue
                
            position_exists = False
            for bp in broker_positions_data:
                if (bp.get('tsym') == pos['symbol'] and 
                    str(bp.get('token')) == str(pos['token']) and
                    float(bp.get('netqty', 0)) != 0):
                    position_exists = True
                    break
            
            if not position_exists:
                logger.log("INFO", f"{leg.upper()} position not found in broker - already closed")
                self.positions[leg] = self._empty_position()
                continue
                
            try:
                if not self._place_order(pos['symbol'], pos['token'], 'BUY'):
                    all_closed = False
                    logger.log("ERROR", f"Failed to close {leg} position")
                else:
                    self.positions[leg] = self._empty_position()
            except Exception as e:
                all_closed = False
                logger.log("ERROR", f"Error closing {leg} position: {str(e)}")
        
        if "End of trading day" in reason or "Trend reversal" in reason:
            for leg in ['ce', 'pe']:
                pos = self.hedge_positions[leg]
                if not pos['symbol']:
                    continue
                    
                hedge_exists = False
                for bp in broker_positions_data:
                    if (bp.get('tsym') == pos['symbol'] and 
                        str(bp.get('token')) == str(pos['token']) and
                        float(bp.get('netqty', 0)) != 0):
                        hedge_exists = True
                        break
                
                if not hedge_exists:
                    logger.log("INFO", f"Hedge {leg.upper()} position not found in broker - already closed")
                    self.hedge_positions[leg] = self._empty_position()
                    continue
                    
                try:
                    if not self._place_order(pos['symbol'], pos['token'], 'SELL'):
                        all_closed = False
                        logger.log("ERROR", f"Failed to close hedge {leg} position")
                    else:
                        self.hedge_positions[leg] = self._empty_position()
                except Exception as e:
                    all_closed = False
                    logger.log("ERROR", f"Error closing hedge {leg} position: {str(e)}")
        
        if all_closed:
            self.state = "COMPLETED" if reason == "End of trading day" else "STOPPED_OUT"
            logger.log("TRADE", f"All positions successfully closed: {reason}")
            self._log_state(status=self.state, comments=f"Exited all positions: {reason}")

    def _enter_real_leg(self, leg: str):
        """Enter real trade for surviving leg when other virtual SL is hit"""
        expiry_date = self._get_current_expiry()
        if not expiry_date:
            logger.log("ERROR", "No valid expiry date found for real leg entry")
            return
        
        expiry_str = expiry_date.strftime("%d-%b-%Y").upper()
        
        current_strike = round(self.current_close/100)*100
        hedge_strike, hedge_ltp = self._find_hedge_strike_directional(current_strike, leg.upper(), expiry_str)
        
        if hedge_strike:
            hedge_symbol, hedge_token = self._get_option_symbol_from_chain(hedge_strike, leg.upper(), expiry_str)
            if hedge_symbol and self._place_order(hedge_symbol, hedge_token, 'BUY', 75):
                self.hedge_positions[leg].update({
                    'symbol': hedge_symbol,
                    'token': hedge_token,
                    'entry_price': hedge_ltp,
                    'ltp': hedge_ltp
                })
                logger.log("HEDGE", f"Bought hedge {leg.upper()} {hedge_symbol} @ {hedge_ltp:.2f}")
        
        ce_data, pe_data = self._select_options(expiry_date)
        
        if leg == 'ce':
            selected = ce_data
            opposite_leg = 'pe'
        else:
            selected = pe_data
            opposite_leg = 'ce'
        
        if not selected:
            logger.log("ERROR", f"No valid option found for {leg.upper()} entry")
            return
        
        symbol, token, ltp = selected
        
        if not self._place_order(symbol, token, 'SELL'):
            logger.log("ERROR", f"Failed to place real {leg.upper()} order")
            return
        
        self.positions[opposite_leg] = self._empty_position()
        
        initial_sl = math.ceil(ltp * self.INITIAL_SL_MULTIPLIER * self.SL_ROUNDING_FACTOR) / self.SL_ROUNDING_FACTOR
        self.positions[leg].update({
            'symbol': symbol,
            'token': token,
            'entry_price': ltp,
            'ltp': ltp,
            'initial_sl': initial_sl,
            'current_sl': initial_sl,
            'sl_hit': False,
            'max_profit_price': ltp,
            'trailing_step': 0
        })
        
        self.state = "ACTIVE"
        self._log_state(
            status='ACTIVE', 
            comments=f"Real {leg.upper()} position taken after virtual {opposite_leg.upper()} SL",
            **{f"{leg}_sl_price": self.positions[leg]['current_sl']}
        )
        logger.log("TRADE", f"Real {leg.upper()} entered at {ltp}, Initial SL={self.positions[leg]['initial_sl']:.2f}")

    # ---------------------- Trailing SL ----------------------
    def _update_trailing_sl(self, leg: str, current_price: float):
        """Update trailing stop loss based on current price movement"""
        pos = self.positions[leg]
        entry_price = pos['entry_price']
        
        if entry_price is None:
            logger.log("WARNING", f"Cannot update trailing SL for {leg.upper()} - entry price is None")
            return
        
        max_profit = pos.get('max_profit_price', entry_price)
        
        # Calculate profit percentage from entry
        profit_pct = ((entry_price - current_price) / entry_price) * 100
        
        # Determine which trailing step we should be at
        trailing_step = 0
        for i, step_pct in enumerate([10, 20, 30, 40, 50]):
            if profit_pct >= step_pct:
                trailing_step = i + 1
        
        # Only update if we've achieved a new trailing step
        if trailing_step > pos.get('trailing_step', 0):
            # Calculate new SL based on trailing step
            if trailing_step < len(self.TRAILING_SL_STEPS):
                new_sl_multiplier = self.TRAILING_SL_STEPS[trailing_step]
            else:
                new_sl_multiplier = self.TRAILING_SL_STEPS[-1]
            
            new_sl = math.ceil(entry_price * new_sl_multiplier * self.SL_ROUNDING_FACTOR) / self.SL_ROUNDING_FACTOR
            
            if new_sl < pos.get('current_sl', float('inf')):
                pos['current_sl'] = new_sl
                pos['trailing_step'] = trailing_step
                
                self._log_state(
                    status=self.state,
                    comments=f"{leg.upper()} trailing SL updated to {new_sl:.2f} (Step {trailing_step})",
                    **{f"{leg}_sl_price": new_sl}
                )
                
                logger.log("TRAILING", f"{leg.upper()} trailing SL updated: {new_sl:.2f} "
                        f"(Step {trailing_step}, {profit_pct:.1f}% profit)")

    # ---------------------- Broker Helpers ----------------------
    def _get_position_price(self, position: Dict[str, Any]) -> float:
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
        return buy_price if buy_price > 0 else sell_price

    def _get_option_ltp(self, symbol: str) -> float:
        try:
            client = self.client_manager.clients[0][2]
            quote = client.get_quotes("NSE", symbol)
            if quote and 'lp' in quote:
                return float(quote['lp'])
            return 0.0
        except Exception as e:
            logger.log("WARNING", f"Failed to get LTP for {symbol}: {str(e)}")
            return 0.0

    def _place_order(self, symbol: str, token: str, action: str, quantity: int = 75) -> bool:
        try:
            client = self.client_manager.clients[0][2]
            order_result = client.place_order(
                buy_or_sell=action.upper(),
                product_type='I',
                exchange='NFO',
                tradingsymbol=symbol,
                quantity=quantity,
                discloseqty=0,
                price_type='MKT',
                price=0.0,
                trigger_price=None,
                retention='DAY',
                remarks=f"IBBM_{action.upper()}_{symbol}"
            )
            if order_result and order_result.get('stat') == 'Ok':
                logger.log("ORDER", f"{action.upper()} order for {symbol} placed successfully")
                return True
            else:
                logger.log("ERROR", f"Failed to place {action.upper()} order for {symbol}: {order_result}")
                return False
        except Exception as e:
            logger.log("ERROR", f"Error placing {action.upper()} order for {symbol}: {str(e)}")
            return False

    # ---------------------- Validation ----------------------
    def _validate_positions(self, update_prices: bool = False):
        """Validate positions against broker positions"""
        try:
            client = self.client_manager.clients[0][2]
            broker_positions = client.get_positions()
            
            # Handle different response formats
            if isinstance(broker_positions, dict) and 'data' in broker_positions:
                broker_positions_data = broker_positions.get('data', [])
            elif isinstance(broker_positions, list):
                broker_positions_data = broker_positions  # Direct list response
            else:
                broker_positions_data = []
            
            for leg in ['ce', 'pe']:
                pos = self.positions[leg]
                if not pos['symbol']:
                    continue
                
                found = False
                for bp in broker_positions_data:
                    if (bp.get('tsym') == pos['symbol'] and 
                        str(bp.get('token')) == str(pos['token']) and
                        float(bp.get('netqty', 0)) < 0):
                        found = True
                        if update_prices:
                            pos['entry_price'] = self._get_position_price(bp)
                            initial_sl = math.ceil(pos['entry_price'] * self.INITIAL_SL_MULTIPLIER * self.SL_ROUNDING_FACTOR) / self.SL_ROUNDING_FACTOR
                            pos['initial_sl'] = initial_sl
                            pos['current_sl'] = initial_sl
                            pos['max_profit_price'] = pos['entry_price']
                            pos['trailing_step'] = 0
                        break
                
                if not found:
                    logger.log("WARNING", f"{leg.upper()} position not found in broker - resetting")
                    self.positions[leg] = self._empty_position()
            
            if not any(self.positions[leg]['symbol'] for leg in ['ce', 'pe']):
                raise ValueError("No valid positions found in broker")
                
        except Exception as e:
            logger.log("ERROR", f"Position validation failed: {str(e)}")
            raise ValueError(f"Position validation failed: {str(e)}")

    # ---------------------- State Management ----------------------
    def _recover_state_from_file(self):
        """Recover strategy state from CSV file"""
        try:
            df = pd.read_csv(self.current_state_file)
            if len(df) == 0:
                logger.log("WARNING", "State file empty - cannot recover")
                return
                
            last_state = df.iloc[-1]
            self.state = last_state['status']
            
            for leg in ['ce', 'pe']:
                symbol_col = f"{leg}_symbol"
                sl_col = f"{leg}_sl_price"
                
                if symbol_col in last_state and pd.notna(last_state[symbol_col]):
                    self.positions[leg]['symbol'] = last_state[symbol_col]
                    self.positions[leg]['current_sl'] = last_state.get(sl_col)
                    self.positions[leg]['sl_hit'] = False
            
            logger.log("RECOVERY", f"Recovered state: {self.state}")
            
        except Exception as e:
            logger.log("ERROR", f"State recovery failed: {str(e)}")
            self.state = "WAITING"

    def _check_manual_exits(self):
        """Check if positions were manually exited - ONLY FOR ACTIVE REAL POSITIONS"""
        try:
            # Only check for manual exits if we're in ACTIVE state with real positions
            if self.state != "ACTIVE":
                return
                
            # Don't check during non-trading hours
            current_time = ISTTimeUtils.current_time()
            if not (self.TRADING_START_TIME <= current_time <= self.TRADING_END_TIME):
                return
                
            client = self.client_manager.clients[0][2]
            broker_positions = client.get_positions()
            
            # Handle different response formats
            if isinstance(broker_positions, dict) and 'data' in broker_positions:
                broker_positions_data = broker_positions.get('data', [])
            elif isinstance(broker_positions, list):
                broker_positions_data = broker_positions
            else:
                broker_positions_data = []
            
            for leg in ['ce', 'pe']:
                pos = self.positions[leg]
                # Skip if no symbol or if this is a virtual position (not yet entered)
                if not pos['symbol'] or self.state == "VIRTUAL_ACTIVE":
                    continue
                
                found = False
                for bp in broker_positions_data:
                    if isinstance(bp, dict):
                        tsym = bp.get('tsym')
                        token = bp.get('token')
                        netqty = bp.get('netqty', 0)
                        
                        if (tsym == pos['symbol'] and 
                            str(token) == str(pos['token']) and
                            float(netqty) < 0):
                            found = True
                            break
                
                if not found and not pos['sl_hit']:
                    logger.log("MANUAL", f"{leg.upper()} position manually exited - updating state")
                    self.positions[leg] = self._empty_position()
            
            # Only update state if we were in ACTIVE mode and lost all positions
            if (self.state == "ACTIVE" and 
                not any(self.positions[leg]['symbol'] for leg in ['ce', 'pe'])):
                self.state = "STOPPED_OUT"
                self._log_state(status=self.state, comments="All positions manually exited")
                
        except Exception as e:
            logger.log("ERROR", f"Manual exit check failed: {str(e)}")

    # ---------------------- Logging ----------------------
    def _log_state(self, status: str, comments: str = "", **kwargs):
        """Log strategy state to CSV file"""
        try:
            data = {
                'timestamp': ISTTimeUtils.now().strftime("%Y-%m-%d %H:%M:%S"),
                'status': status,
                'comments': comments,
                'nifty_price': self.current_close,
                'nifty_ma12': self.current_ma12,
                'trend': self.current_trend
            }
            
            for leg in ['ce', 'pe']:
                pos = self.positions[leg]
                data.update({
                    f"{leg}_symbol": pos.get('symbol'),
                    f"{leg}_entry_price": pos.get('entry_price'),
                    f"{leg}_ltp": pos.get('ltp'),
                    f"{leg}_sl_price": pos.get('current_sl'),
                    f"{leg}_trailing_step": pos.get('trailing_step', 0)
                })
            
            data.update(kwargs)
            
            df = pd.DataFrame([data])
            df.to_csv(self.current_state_file, mode='a', header=not os.path.exists(self.current_state_file), index=False)
            
        except Exception as e:
            logger.log("ERROR", f"Failed to log state: {str(e)}")