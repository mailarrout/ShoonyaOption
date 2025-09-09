# modules/common_utils.py
import os
import math
from datetime import datetime, timedelta
from pytz import timezone

IST = timezone('Asia/Kolkata')

class CommonUtils:
    @staticmethod
    def get_ist_time():
        """Get current time in IST timezone"""
        return datetime.now(IST)
    
    @staticmethod
    def format_ist_timestamp():
        """Format current time as IST timestamp string"""
        return CommonUtils.get_ist_time().strftime('%Y-%m-%d %H:%M:%S IST')
    
    @staticmethod
    def calculate_sl_price(symbol, entry_price):
        """Calculate SL price based on symbol type"""
        try:
            if 'CE' in symbol or 'PE' in symbol:
                return math.ceil(entry_price * 1.20 * 20) / 20
            return entry_price * 1.20
        except Exception:
            return entry_price * 1.20  # Fallback
    
    @staticmethod
    def ensure_directory(path):
        """Ensure directory exists, create if not"""
        os.makedirs(path, exist_ok=True)
        return path
    
    @staticmethod
    def get_data_filename(file_type, base_dir="logs"):
        """Generate standardized filename for data files"""
        date_str = CommonUtils.get_ist_time().strftime('%Y-%m-%d')
        return os.path.join(CommonUtils.ensure_directory(base_dir), f"{date_str}_{file_type}.csv")
    
    @staticmethod
    def is_market_hours():
        """Check if current time is within market hours (9:15 AM to 3:30 PM IST)"""
        current_time = CommonUtils.get_ist_time().time()
        market_open = datetime.strptime("09:15:00", "%H:%M:%S").time()
        market_close = datetime.strptime("15:30:00", "%H:%M:%S").time()
        return market_open <= current_time <= market_close