import os
from datetime import datetime
import pandas as pd
import pyotp
from api_helper import ShoonyaApiPy
from PyQt5.QtWidgets import QMessageBox
from pytz import timezone
from modules.app_logger import logger  # Import the central logger

IST = timezone('Asia/Kolkata')

class ClientManager:
    def __init__(self, ui):
        self.ui = ui
        self.clients = []  # Stores (client_name, client_id, client_object)
        self.initialized = False
        logger.log("INFO", f"ClientManager initialized at {datetime.now(IST).strftime('%Y-%m-%d %H:%M:%S IST')}", ui)

    def load_clients(self):
        """Load client credentials from file and initialize API connections"""
        try:
            start_time = datetime.now(IST)
            logger.log("INFO", "Starting client loading process", self.ui)
            
            # Clear existing clients before loading new ones
            for _, _, client in self.clients:
                try:
                    client.logout()  # Properly logout if needed
                    logger.log("INFO", "Logged out existing client", self.ui)
                except Exception as e:
                    logger.log("ERROR", f"Error logging out client: {str(e)}", self.ui)
            self.clients = []  # Clear the clients list

            if not os.path.exists("ClientInfo.txt"):
                msg = "ClientInfo.txt not found"
                logger.log("ERROR", msg, self.ui)
                QMessageBox.critical(self.ui, "Error", msg)
                return False

            df = pd.read_csv("ClientInfo.txt")
            if df.empty:
                msg = "ClientInfo.txt is empty"
                logger.log("WARNING", msg, self.ui)
                QMessageBox.warning(self.ui, "Warning", msg)
                return False

            success_count = 0
            for _, row in df.iterrows():
                try:
                    login_time = datetime.now(IST)
                    twoFA = pyotp.TOTP(row["token"]).now()

                    client = ShoonyaApiPy()  # Create new client instance
                    ret = client.login(
                        userid=row["Client ID"],
                        password=row["Password"],
                        twoFA=twoFA,
                        vendor_code=row["vc"],
                        api_secret=row["app_key"],
                        imei=row["imei"]
                    )

                    if ret and ret.get('stat') == 'Ok':
                        client_name = row.get("Client Name", row["Client ID"])
                        self.clients.append((client_name, row["Client ID"], client))
                        success_count += 1
                        logger.log("INFO", f"{client_name} logged in successfully at {login_time.strftime('%H:%M:%S IST')}", self.ui)
                    else:
                        error_msg = ret.get('emsg', 'Unknown error') if ret else 'No response'
                        logger.log("ERROR", f"Failed {row['Client ID']} at {login_time.strftime('%H:%M:%S IST')}: {error_msg}", self.ui)
                        client = None  # Ensure failed client isn't kept

                except Exception as e:
                    logger.log("ERROR", f"{row['Client ID']} login failed at {datetime.now(IST).strftime('%H:%M:%S IST')}: {str(e)}", self.ui)
                    client = None  # Ensure failed client isn't kept

            self.initialized = success_count > 0
            duration = (datetime.now(IST) - start_time).total_seconds()
            if self.initialized:
                logger.log("INFO", f"Successfully loaded {success_count}/{len(df)} clients in {duration:.2f} seconds", self.ui)
                # Automatically retrieve margin details after successful login
                self._day_available_margin_detl()
            else:
                logger.log("ERROR", f"Failed to load any clients (took {duration:.2f} seconds)", self.ui)
            return self.initialized

        except Exception as e:
            logger.log("CRITICAL", f"Client load failed at {datetime.now(IST).strftime('%H:%M:%S IST')}: {str(e)}", self.ui)
            QMessageBox.critical(self.ui, "Error", f"Client load failed: {str(e)}")
            return False

    def load_expiry_dates(self):
        """Load expiry dates from NFO_symbols.txt and populate the dropdown"""
        try:
            start_time = datetime.now(IST)
            logger.log("INFO", "Starting expiry dates loading process", self.ui)
            
            if not os.path.exists("NFO_symbols.txt"):
                msg = "NFO_symbols.txt not found"
                logger.log("WARNING", msg, self.ui)
                QMessageBox.warning(self.ui, "Warning", msg)
                return

            pd.set_option('display.max_rows', None)
            pd.set_option('display.max_columns', None)
            pd.set_option('display.width', None)
            pd.set_option('display.max_colwidth', None)

            df = pd.read_csv("NFO_symbols.txt")
            df = df[(df["Instrument"].str.strip() == "OPTIDX") &
                    (df["Symbol"].str.strip() == "NIFTY")]

            # Convert expiry dates to IST timezone-aware datetime
            df['Expiry'] = pd.to_datetime(
                df['Expiry'].astype(str).str.strip(),
                format='%d-%b-%Y',
                errors='coerce'
            ).dt.tz_localize(IST)

            df = df[df['Expiry'].notna()]

            today = datetime.now(IST).date()
            today = pd.to_datetime(today).tz_localize(IST)
            max_day = today + pd.Timedelta(days=50)
            df = df[(df['Expiry'] >= today) & (df['Expiry'] <= max_day)]

            unique_expiries = sorted(
                df['Expiry'].dt.strftime('%d-%b-%Y').unique(),
                key=lambda x: datetime.strptime(x, '%d-%b-%Y')
            )

            self.ui.ExpiryListDropDown.clear()
            self.ui.ExpiryListDropDown.addItems(unique_expiries)

            duration = (datetime.now(IST) - start_time).total_seconds()
            if not unique_expiries:
                msg = f"No valid expiry dates found (took {duration:.2f} seconds)"
                logger.log("WARNING", msg, self.ui)
                self.ui.ExpiryListDropDown.addItem("No valid expiries")
            else:
                msg = f"Loaded {len(unique_expiries)} expiry dates in {duration:.2f} seconds"
                logger.log("INFO", msg, self.ui)
                self.ui.statusBar().showMessage(f"Expiry dates loaded at {datetime.now(IST).strftime('%H:%M:%S IST')}")

        except Exception as e:
            logger.log("ERROR", f"Error loading expiry dates at {datetime.now(IST).strftime('%H:%M:%S IST')}: {str(e)}", self.ui)
            self.ui.ExpiryListDropDown.addItem("Error loading expiries")
            self.ui.statusBar().showMessage(f"Error loading expiry dates at {datetime.now(IST).strftime('%H:%M:%S IST')}")
            raise

    def _day_available_margin_detl(self):
        """Simple margin details retrieval and save to CSV - appends to same day file"""
        try:
            if not self.clients:
                logger.log("WARNING", "No clients available for margin details", self.ui)
                return False

            os.makedirs("logs", exist_ok=True)
            margin_data = []
            
            for client_name, client_id, client in self.clients:
                try:
                    ret = client.get_limits()
                    if ret and ret.get('stat') == 'Ok':
                        data = {
                            'client_name': client_name, 
                            'client_id': client_id,
                            'retrieval_time': datetime.now(IST).strftime('%Y-%m-%d %H:%M:%S IST')
                        }
                        data.update(ret)
                        margin_data.append(data)
                        logger.log("INFO", f"Margin retrieved for {client_name}", self.ui)
                    else:
                        error_msg = ret.get('emsg', 'Unknown error') if ret else 'No response'
                        logger.log("ERROR", f"Margin failed for {client_name}: {error_msg}", self.ui)
                except Exception as e:
                    logger.log("ERROR", f"Exception for {client_name}: {str(e)}", self.ui)

            if margin_data:
                # Use same filename for the entire day (YYYY-MM-DD format)
                filename = f"{datetime.now(IST).strftime('%Y-%m-%d')}-day_available_margin_detl.csv"
                filepath = os.path.join("logs", filename)
                
                # Append to existing file or create new one
                if os.path.exists(filepath):
                    # Append without header
                    pd.DataFrame(margin_data).to_csv(filepath, mode='a', header=False, index=False)
                    logger.log("INFO", f"Appended margin details to {filename}", self.ui)
                else:
                    # Create new file with header
                    pd.DataFrame(margin_data).to_csv(filepath, index=False)
                    logger.log("INFO", f"Created new margin details file: {filename}", self.ui)
                    
                return True
                
            logger.log("WARNING", "No margin data was collected from any client", self.ui)
            return False
            
        except Exception as e:
            logger.log("ERROR", f"Margin details function failed: {str(e)}", self.ui)
            return False