import os
import csv
from datetime import datetime, time as dt_time, timedelta
from PyQt5.QtCore import QTimer
from modules.app_logger import logger
import pytz
import pandas as pd

class Strategy920AM:
    def __init__(self, ui, client_manager, testing_mode=False):
        self.ui = ui
        self.client_manager = client_manager
        self.ist = pytz.timezone("Asia/Kolkata")
        self.entry_time = dt_time(21, 15)  # 9:30 AM IST
        self.exit_time = dt_time(21, 20)   # 9:45 AM IST
        self.analysis_time = dt_time(21, 16)  # 9:20 AM IST
        self.testing_mode = testing_mode
        self.active_trade = None
        self.selected_options = None
        self.entry_prices = {}
        self.timer = QTimer()
        self.timer.timeout.connect(self.monitor_strategy)
        self.entry_check_timer = None
        self.exit_check_timer = None
        
        self.setup_csv_logging()
        self.schedule_strategy()
    
    def setup_csv_logging(self):
        """Setup CSV file for logging trades"""
        try:
            self.log_dir = os.path.join(os.path.dirname(__file__), '..', 'logs')
            os.makedirs(self.log_dir, exist_ok=True)
            
            current_date = datetime.now(self.ist).strftime('%Y-%m-%d')
            self.csv_file = os.path.join(self.log_dir, f"{current_date}-strategy_920.csv")
            
            if not os.path.exists(self.csv_file):
                with open(self.csv_file, 'w', newline='') as file:
                    writer = csv.writer(file)
                    writer.writerow(['Timestamp', 'Level', 'Message', 'Symbol', 'Action', 'Price', 'Quantity', 'P&L', 'Reason'])
            
        except Exception as e:
            logger.log("ERROR", f"Error setting up CSV logging: {str(e)}", self.ui)
    
    def log_to_csv(self, level, message, symbol=None, action=None, price=None, quantity=None, pnl=None, reason=None):
        """Log trade details to CSV file"""
        try:
            timestamp = datetime.now(self.ist).strftime('%Y-%m-%d %H:%M:%S')
            with open(self.csv_file, 'a', newline='') as file:
                writer = csv.writer(file)
                writer.writerow([timestamp, level, message, symbol, action, price, quantity, pnl, reason])
        except Exception as e:
            logger.log("ERROR", f"Error writing to CSV: {str(e)}", self.ui)
    
    def schedule_strategy(self):
        """Schedule the strategy to run"""
        if self.testing_mode:
            QTimer.singleShot(5000, self.start_strategy)
        else:
            now_ist = datetime.now(self.ist)
            target_time = now_ist.replace(hour=9, minute=20, second=0, microsecond=0)
            if now_ist.time() > self.analysis_time:
                target_time += timedelta(days=1)
            delay_ms = int((target_time - now_ist).total_seconds() * 1000)
            QTimer.singleShot(delay_ms, self.start_strategy)
    
    def start_strategy(self):
        """Start the strategy monitoring"""
        logger.log("INFO", "920AM strategy started", self.ui)
        self.log_to_csv("INFO", "Strategy started")
        self.timer.start(60000)
    
    def monitor_strategy(self):
        """Monitor strategy conditions"""
        now_ist = datetime.now(self.ist)
        current_time = now_ist.time()
        
        # Check if strategy time has ended (after 9:45 AM)
        if current_time > self.exit_time and not self.active_trade:
            self.stop_strategy_monitoring()
            return
        
        if current_time.hour == self.analysis_time.hour and current_time.minute == self.analysis_time.minute:
            self.find_options()
        elif current_time.hour == self.entry_time.hour and current_time.minute == self.entry_time.minute:
            self.start_entry_monitoring()
        elif (current_time.hour == self.exit_time.hour and current_time.minute == self.exit_time.minute) or self.active_trade:
            self.monitor_exit_conditions()

    def stop_strategy_monitoring(self):
        """Stop all strategy monitoring and timers"""
        # Stop main strategy timer
        if self.timer.isActive():
            self.timer.stop()
            logger.log("INFO", "920AM strategy monitoring stopped - time ended", self.ui)
            self.log_to_csv("INFO", "Strategy monitoring stopped - time ended")
        
        # Stop entry monitoring timer
        if self.entry_check_timer and self.entry_check_timer.isActive():
            self.entry_check_timer.stop()
            logger.log("INFO", "Entry monitoring stopped", self.ui)
        
        # Stop exit monitoring timer
        if self.exit_check_timer and self.exit_check_timer.isActive():
            self.exit_check_timer.stop()
            logger.log("INFO", "Exit monitoring stopped", self.ui)
        
        # Clear any active trade
        if self.active_trade:
            logger.log("INFO", f"Active trade cleared: {self.active_trade['symbol']}", self.ui)
            self.active_trade = None
            
            
    def find_options(self):
        """Find CE and PE options with LTP around 160-200"""
        try:
            spot_price = self.get_spot_price()
            if not spot_price:
                return
            
            self.selected_options = self.find_options_near_180(spot_price)
            if not self.selected_options:
                logger.log("WARNING", "No suitable options found", self.ui)
                return
                
            ce_info = self.selected_options['CE']
            pe_info = self.selected_options['PE']
            logger.log("INFO", f"CE={ce_info['symbol']} (LTP: {ce_info['ltp']}), PE={pe_info['symbol']} (LTP: {pe_info['ltp']})", self.ui)
            
        except Exception as e:
            logger.log("ERROR", f"Error finding options: {str(e)}", self.ui)
    
    def get_spot_price(self):
        """Get current spot price"""
        try:
            # Get spot price from option loader or direct API call
            if hasattr(self.ui, 'option_loader') and self.ui.option_loader.spot_price:
                return self.ui.option_loader.spot_price['raw']
            return None
        except:
            return None
    
    def find_options_near_180(self, spot_price):
        """Find options with LTP near 180"""
        client = self.get_client()
        if not client:
            return None
        
        try:
            df = pd.read_csv("NFO_symbols.txt")
            df = df[(df["Instrument"].str.strip() == "OPTIDX") & (df["Symbol"].str.strip() == "NIFTY")]
            
            expiry_date_str = self.ui.ExpiryListDropDown.currentText().upper()
            df_current_expiry = df[df['Expiry'] == expiry_date_str]
            
            if len(df_current_expiry) == 0:
                return None
            
            rounded_spot = round(spot_price / 50) * 50
            strike_count = int(self.ui.StrikeNumberQLine.text())
            
            ce_option = self.find_best_option(client, df_current_expiry, 'CE', rounded_spot, strike_count)
            pe_option = self.find_best_option(client, df_current_expiry, 'PE', rounded_spot, strike_count)
            
            return {'CE': ce_option, 'PE': pe_option} if ce_option and pe_option else None
            
        except Exception as e:
            logger.log("ERROR", f"Error finding options: {str(e)}", self.ui)
            return None
    
    def find_best_option(self, client, df, option_type, base_strike, strike_count):
        """Find best option for given type"""
        best_option = None
        min_diff = float('inf')
        
        strikes_to_check = []
        if option_type == 'CE':
            strikes_to_check = [base_strike - (i * 50) for i in range(strike_count)]
        else:
            strikes_to_check = [base_strike + (i * 50) for i in range(strike_count)]
        
        filtered_df = df[(df['OptionType'] == option_type) & (df['StrikePrice'].isin(strikes_to_check))]
        
        for _, row in filtered_df.iterrows():
            try:
                quote = client.get_quotes('NFO', str(row['Token']))
                ltp = float(quote.get('lp', 0)) if quote and quote.get('stat') == 'Ok' else 0
                
                if 160 <= ltp <= 200:
                    diff = abs(ltp - 180)
                    if diff < min_diff:
                        min_diff = diff
                        best_option = {
                            'symbol': row['TradingSymbol'],
                            'strike': row['StrikePrice'],
                            'token': row['Token'],
                            'ltp': ltp
                        }
            except:
                continue
        
        return best_option
    
    def get_client(self):
        """Get active client"""
        return self.client_manager.clients[0][2] if self.client_manager.clients else None
    
    def start_entry_monitoring(self):
        """Start monitoring for entry"""
        if not self.selected_options:
            return
        
        client = self.get_client()
        if not client:
            return
        
        # Get entry prices
        for option_type, option_data in self.selected_options.items():
            quote = client.get_quotes('NFO', str(option_data['token']))
            entry_price = float(quote.get('lp', 0)) if quote and quote.get('stat') == 'Ok' else 0
            if entry_price > 0:
                self.entry_prices[option_type] = entry_price
        
        self.entry_check_timer = QTimer()
        self.entry_check_timer.timeout.connect(self.check_entry)
        self.entry_check_timer.start(5000)
        QTimer.singleShot(300000, self.stop_entry_monitoring)
    
    def check_entry(self):
        """Check for entry condition"""
        if self.active_trade:
            self.stop_entry_monitoring()
            return
        
        client = self.get_client()
        if not client:
            return
        
        for option_type, option_data in self.selected_options.items():
            quote = client.get_quotes('NFO', str(option_data['token']))
            current_price = float(quote.get('lp', 0)) if quote and quote.get('stat') == 'Ok' else 0
            
            if current_price > 0 and abs(current_price - 180) <2:
                self.enter_trade(option_type, option_data)
                return
    
    def enter_trade(self, option_type, option_data):
        """Enter the trade"""
        client = self.get_client()
        if not client:
            return
        
        try:
            # Get current price for order placement
            quote = client.get_quotes('NFO', str(option_data['token']))
            current_price = float(quote.get('lp', 0)) if quote and quote.get('stat') == 'Ok' else 0
            
            if current_price <= 0:
                logger.log("ERROR", f"Invalid price for {option_data['symbol']}", self.ui)
                return
            
            # Place BUY order
            order_response = client.place_order(
                buy_or_sell="B",
                product_type="M",
                exchange="NFO",
                tradingsymbol=option_data['symbol'],
                quantity=75,
                discloseqty=0,
                price_type="MKT",
                price=0,
                trigger_price=0,
                retention="DAY",
                remarks="920AM_Entry"
            )
            
            logger.log("INFO", f"Order placed: {order_response}", self.ui)
            
            self.active_trade = {
                'symbol': option_data['symbol'],
                'entry_price': current_price,
                'entry_time': datetime.now(self.ist),
                'token': option_data['token'],
                'order_id': order_response.get('norenordno', 'N/A')
            }
            
            logger.log("INFO", f"Entry: {option_data['symbol']} at {current_price}", self.ui)
            self.log_to_csv("TRADE", "Entry", symbol=option_data['symbol'], 
                          action="BUY", price=current_price, quantity=75)
            
            self.start_exit_monitoring()
            
        except Exception as e:
            logger.log("ERROR", f"Error entering trade: {str(e)}", self.ui)
            self.log_to_csv("ERROR", f"Error entering trade: {str(e)}")
    
    def start_exit_monitoring(self):
        """Start monitoring for exit"""
        if not self.active_trade:
            return
        
        self.exit_check_timer = QTimer()
        self.exit_check_timer.timeout.connect(self.monitor_exit_conditions)
        self.exit_check_timer.start(10000)
    

    
    def exit_trade(self, reason):
        """Exit the trade"""
        if not self.active_trade:
            return
        
        client = self.get_client()
        if not client:
            return
        
        try:
            # Get current price for exit
            quote = client.get_quotes('NFO', str(self.active_trade['token']))
            exit_price = float(quote.get('lp', 0)) if quote and quote.get('stat') == 'Ok' else 0
            
            # Place SELL order
            order_response = client.place_order(
                buy_or_sell="S",
                product_type="M",
                exchange="NFO",
                tradingsymbol=self.active_trade['symbol'],
                quantity=75,
                discloseqty=0,
                price_type="MKT",
                price=0,
                trigger_price=0,
                retention="DAY",
                remarks="920AM_Exit"
            )
            
            logger.log("INFO", f"Exit order placed: {order_response}", self.ui)
            
            # Calculate P&L
            pnl = (exit_price - self.active_trade['entry_price']) * 75
            
            logger.log("INFO", f"Exit: {self.active_trade['symbol']} at {exit_price}, P&L: {pnl:.2f}, Reason: {reason}", self.ui)
            self.log_to_csv("TRADE", "Exit", symbol=self.active_trade['symbol'], 
                          action="SELL", price=exit_price, quantity=75, pnl=pnl, reason=reason)
            
            # Clear trade
            self.active_trade = None
            if self.exit_check_timer:
                self.exit_check_timer.stop()
                self.exit_check_timer = None
            
        except Exception as e:
            logger.log("ERROR", f"Error exiting trade: {str(e)}", self.ui)
            self.log_to_csv("ERROR", f"Error exiting trade: {str(e)}")
    
    def stop_entry_monitoring(self):
        """Stop entry monitoring"""
        if self.entry_check_timer:
            self.entry_check_timer.stop()
            self.entry_check_timer = None
        
        if not self.active_trade:
            logger.log("INFO", "Entry monitoring stopped - no option reached 180", self.ui)
            self.log_to_csv("INFO", "Entry monitoring stopped")


    def monitor_exit_conditions(self):
        """Monitor exit conditions"""
        if not self.active_trade:
            return
        
        client = self.get_client()
        if not client:
            return
        
        # Check if strategy time has ended
        now_ist = datetime.now(self.ist)
        if now_ist.time() > self.exit_time:
            self.exit_trade("Time exit (strategy ended)")
            return
        
        # Check price exit conditions
        quote = client.get_quotes('NFO', str(self.active_trade['token']))
        current_price = float(quote.get('lp', 0)) if quote and quote.get('stat') == 'Ok' else 0
        
        if current_price > 0:
            if abs(current_price - 160) <= 5:
                self.exit_trade("LTP touched 160")
            elif abs(current_price - 220) <= 5:
                self.exit_trade("LTP touched 220")            