from PyQt5.QtWidgets import QMainWindow, QPushButton, QMessageBox
from PyQt5 import uic
from PyQt5.QtCore import QTimer
from datetime import datetime 
from pytz import timezone
from modules.app_logger import logger  # Central logger import

IST = timezone('Asia/Kolkata')

class TradingUI(QMainWindow):
    def __init__(self):
        super().__init__()
        try:
            start_time = datetime.now(IST)
            uic.loadUi("Dashboard.ui", self)
            logger.log("INFO", f"UI loaded successfully at {start_time.strftime('%Y-%m-%d %H:%M:%S IST')}", self)

            self.client_manager = None
            self.position_manager = None

            # UI Connections
            self.LoadClients.clicked.connect(self.load_clients_clicked)
            self._setup_tables()
            
            load_time = (datetime.now(IST) - start_time).total_seconds()
            logger.log("DEBUG", f"UI initialization completed in {load_time:.2f} seconds", self)
                        
        except Exception as e:
            logger.log("ERROR", f"UI initialization failed at {datetime.now(IST).strftime('%H:%M:%S IST')}: {str(e)}")
            raise

    def load_clients_clicked(self):
        """Handle client loading button click"""
        try:
            start_time = datetime.now(IST)
            logger.log("INFO", f"Client loading initiated at {start_time.strftime('%H:%M:%S IST')}", self)
            
            if self.client_manager and self.position_manager:
                if self.client_manager.load_clients():
                    self.position_manager.start_updates()
                    logger.log("INFO", "Clients, positions and MTM loaded successfully", self)
                    
                    # Load expiry dates with timing
                    expiry_start = datetime.now(IST)
                    logger.log("INFO", "Loading expiry dates...", self)
                    self.client_manager.load_expiry_dates()
                    expiry_time = (datetime.now(IST) - expiry_start).total_seconds()
                    logger.log("INFO", f"Expiry dates loaded in {expiry_time:.2f} seconds", self)
                else:
                    logger.log("ERROR", "Client loading failed", self)
            else:
                logger.log("ERROR", "Manager(s) not initialized when loading clients", self)
                
            total_time = (datetime.now(IST) - start_time).total_seconds()
            logger.log("INFO", f"Client loading process completed in {total_time:.2f} seconds", self)
            
        except Exception as e:
            logger.log("ERROR", f"Error in load_clients_clicked at {datetime.now(IST).strftime('%H:%M:%S IST')}: {str(e)}", self)

    def _setup_tables(self):
        """Initialize tables with headers"""
        try:
            start_time = datetime.now(IST)
            # Position Table
            pos_headers = [
                "Symbol", "PE/CE", "Buy Q", "Sell Q", "Net Q",
                "Sell P", "Buy P", "LTP", "MTM", "PnL", "Product", 
                "Strategy", "Action"
            ]
            widths = [200, 60, 80, 80, 80, 60, 60, 60, 80, 80, 80, 120, 80]
            self.PositionTable.setColumnCount(len(pos_headers))
            self.PositionTable.setHorizontalHeaderLabels(pos_headers)
            for i, width in enumerate(widths):
                self.PositionTable.setColumnWidth(i, width)

            # Clients Table
            client_headers = ["Client", "MTM", "P&L"]
            widths = [200, 80, 80]
            self.AllClientsTable.setColumnCount(len(client_headers))
            self.AllClientsTable.setHorizontalHeaderLabels(client_headers)
            for i, width in enumerate(widths):
                self.AllClientsTable.setColumnWidth(i, width)
                
            setup_time = (datetime.now(IST) - start_time).total_seconds()
            logger.log("DEBUG", f"Tables initialized in {setup_time:.2f} seconds", self)
        except Exception as e:
            logger.log("ERROR", f"Error setting up tables at {datetime.now(IST).strftime('%H:%M:%S IST')}: {str(e)}", self)
            raise

    def log_message(self, category, message):
        """
        Add a message to the log window with IST timestamp
        Note: This is now only for UI display - actual logging is handled by app_logger
        """
        try:
            timestamp = datetime.now(IST).strftime("%H:%M:%S IST")
            log_entry = f"[{timestamp}] {category}: {message}"
            self.LogsQPlainText.appendPlainText(log_entry)
            self.LogsQPlainText.ensureCursorVisible()
            
            # Auto-scroll to bottom if too many messages
            if self.LogsQPlainText.blockCount() > 1000:
                self.LogsQPlainText.clear()
                self.LogsQPlainText.appendPlainText(f"[{timestamp}] SYSTEM: Cleared log buffer")
        except Exception as e:
            # Fallback to console if UI logging fails
            logger.log("ERROR", f"Failed to display log in UI at {datetime.now(IST).strftime('%H:%M:%S IST')}: {str(e)}")