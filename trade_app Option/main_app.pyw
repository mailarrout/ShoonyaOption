import sys
from PyQt5.QtWidgets import QApplication
from PyQt5.QtCore import QTimer
from modules.interface_loader import TradingUI
from modules.client_manager import ClientManager
from modules.position_manager import PositionManager
from modules.option_loader import OptionLoader
from modules.show_graph import GraphTab
from modules.app_logger import logger
from modules.strategy_ibbm import IBBMStrategy
#from modules.strategy_monthly_straddle import MonthlyStraddleStrategy
#from modules.strategy_intraday_straddle import DailyStraddleStrategy  # Add this import
from datetime import datetime, timedelta
import pytz
import pandas as pd  

class MainApp:
    def __init__(self):
        # Initialize logger at application start with IST timestamp
        ist = pytz.timezone("Asia/Kolkata")
        current_time = datetime.now(ist).strftime('%Y-%m-%d %H:%M:%S IST')
        logger.log("INFO", f"Application starting up at {current_time}")
        
        self.app = QApplication(sys.argv)
        self.ui = TradingUI()
        
        try:
            # Initialize managers with logging
            logger.log("INFO", "Initializing ClientManager")
            self.client_manager = ClientManager(self.ui)
            
            logger.log("INFO", "Initializing PositionManager")
            self.position_manager = PositionManager(self.ui, self.client_manager)
                        
            logger.log("INFO", "Initializing OptionLoader")
            self.option_loader = OptionLoader(self.ui)
             
            self.graph_tab = GraphTab(self.ui, self.client_manager)
             
            self.ibbm_strategy = IBBMStrategy(self.ui, self.client_manager)
            
            logger.log("INFO", "Initializing Monthly Straddle Strategy")
            #self.monthly_straddle_strategy = MonthlyStraddleStrategy(self.ui, self.client_manager)
            
            logger.log("INFO", "Initializing Daily Intraday Straddle Strategy")
            #self.daily_straddle_strategy = DailyStraddleStrategy(self.ui, self.client_manager, self.option_loader)
           
            # Set references in UI
            self.ui.client_manager = self.client_manager
            self.ui.position_manager = self.position_manager
            self.ui.graph_tab = self.graph_tab
            self.ui.option_loader = self.option_loader  # Make option_loader accessible
            
            # 1. Connect button signal (for clicks)
            self.ui.LoadClients.clicked.connect(self.ui.load_clients_clicked)
            
            # 2. Call immediately (runs at startup)
            self.ui.load_clients_clicked()  
            
            # Schedule tasks with IST timing
            ist = pytz.timezone("Asia/Kolkata")
            now_ist = datetime.now(ist)
            
            # Schedule graph calculation after 10 seconds
            QTimer.singleShot(10000, lambda: self.ui.graph_tab.calculate_adjustment_points())
            
            # Schedule IBBM strategy execution after 10 seconds
            QTimer.singleShot(10000, lambda: self.ibbm_strategy.on_execute_strategy_clicked())
            
            # Schedule Daily Straddle Strategy to run immediately
            #QTimer.singleShot(10000, lambda: self.daily_straddle_strategy.check_and_start_strategy())
            logger.log("INFO", "Daily straddle strategy scheduled to run")
 
            self.ui.show()
            logger.log("INFO", f"Application UI shown successfully at {datetime.now(ist).strftime('%Y-%m-%d %H:%M:%S IST')}")

            # === Auto-close at 3:31 PM IST ===
            try:
                target_time = now_ist.replace(hour=15, minute=31, second=0, microsecond=0)

                # If current time is already past 3:31 PM today, schedule for tomorrow
                if now_ist >= target_time:
                    target_time += timedelta(days=1)

                delay_ms = int((target_time - now_ist).total_seconds() * 1000)
                QTimer.singleShot(delay_ms, self.app.quit)
                logger.log("INFO", f"Application will auto-close at {target_time.strftime('%Y-%m-%d %H:%M:%S IST')}")
            except Exception as e:
                logger.log("WARNING", f"Failed to schedule auto-close: {str(e)}")

        except Exception as e:
            logger.log("ERROR", f"Application initialization failed: {str(e)}", self.ui)
            raise 
            
    def run(self):
        ist = pytz.timezone("Asia/Kolkata")
        logger.log("INFO", f"Application running at {datetime.now(ist).strftime('%Y-%m-%d %H:%M:%S IST')}")
        
        try:
            result = self.app.exec_()
            logger.log("INFO", "Application event loop ended normally")
            sys.exit(result)
        except Exception as e:
            logger.log("CRITICAL", f"Application crashed during execution: {str(e)}")
            sys.exit(1)


if __name__ == "__main__":
    try:
        trader = MainApp()
        trader.run()
    except Exception as e:
        ist = pytz.timezone("Asia/Kolkata")
        logger.log("CRITICAL", f"Application crashed at {datetime.now(ist).strftime('%Y-%m-%d %H:%M:%S IST')}: {str(e)}")
        sys.exit(1)