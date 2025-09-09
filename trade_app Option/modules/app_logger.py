import os
import csv
from datetime import datetime
from pytz import timezone

IST = timezone('Asia/Kolkata')

class AppLogger:
    def __init__(self, logs_dir="logs"):
        self.logs_dir = logs_dir
        os.makedirs(self.logs_dir, exist_ok=True)
    
    def log(self, category, message, ui_logger=None):
        """Log message to file and optionally to UI"""
        # Get current time in IST
        now_ist = datetime.now(IST)
        timestamp = now_ist.strftime("%H:%M:%S")
        date_str = now_ist.strftime("%Y-%m-%d")
        datetime_str = now_ist.strftime("%Y-%m-%d %H:%M:%S")
        
        # Create log entry with IST timezone indicator
        log_entry = f"[{datetime_str} IST] {category}: {message}"
        
        # Save to CSV file
        filename = os.path.join(self.logs_dir, f"{date_str}_app_logs.csv")
        file_exists = os.path.isfile(filename)
        
        with open(filename, mode='a', newline='', encoding='utf-8') as f:
            writer = csv.writer(f)
            if not file_exists:
                writer.writerow(["Timestamp (IST)", "Category", "Message"])
            writer.writerow([f"{datetime_str} IST", category, message])
        
        # Print to console (optional)
        print(log_entry)
        
        # If UI logger is provided (like TradingUI instance), also log to UI
        if ui_logger and hasattr(ui_logger, 'log_message'):
            ui_logger.log_message(category, f"{timestamp} {message}")

# Create a single instance to be imported by other modules
logger = AppLogger()