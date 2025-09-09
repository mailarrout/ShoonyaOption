import os
import pandas as pd
import pytz
import time
from datetime import datetime, timedelta
from PyQt5.QtChart import QChart, QChartView, QLineSeries, QDateTimeAxis, QValueAxis
from PyQt5.QtCore import Qt, QTimer, QDateTime, QPointF, QMargins, QTimeZone
from PyQt5.QtGui import QPainter, QColor, QPen, QFont, QBrush
from PyQt5.QtWidgets import QVBoxLayout, QGraphicsSimpleTextItem, QMessageBox, QFileDialog
import winsound
from modules.app_logger import logger
import math
symbol_cache = {}

class GraphTab:
    def __init__(self, ui, client_manager):
        self.ui = ui
        self.ist = pytz.timezone('Asia/Kolkata')
        self.series = {'sold': {}, 'ltp': {}, 'sl': {}}
        self.price_labels = {'sold': {}, 'ltp': {}, 'sl': {}}
        self.plot_data = pd.DataFrame(columns=['DateTime', 'Symbol', 'SoldPrice', 'LTP', 'VWAP', 'SLPrice'])
        self._init_plot()
        self._setup_timer()
        self._wait_for_clients()
        self.ui.LoadGraphDataQPushButton.clicked.connect(self.load_graph_data_from_file)
        self.ui.CalculateAdjustmentPointQPushButton.clicked.connect(self.calculate_adjustment_points)
        self._spot_price_raw = None
        self._spot_price_valid = False
        self._setup_spot_timer()
        self._payoff_timer()
        self.ui.ClearPushButton.clicked.connect(self.clear_graph_and_fields)

    def _init_plot(self):
        """Initialize chart with visible axes and default ranges"""
        self.chart = QChart()
        self.chart.setTitle("Sold Price vs LTP")
        # ✅ Title in white
        self.chart.setTitleBrush(QBrush(Qt.white))

        # ✅ Dark background
        self.chart.setBackgroundBrush(QBrush(QColor("#002B36")))
        self.chart.legend().setAlignment(Qt.AlignRight)
        self.chart.setMargins(QMargins(15, 15, 15, 35))
        legend = self.chart.legend()
        legend.setLabelBrush(QBrush(Qt.white))

        # --- Axis X ---
        self.axisX = QDateTimeAxis()
        self.axisX.setFormat("dd-MM hh:mm:ss")
        self.axisX.setTitleText("Time (IST)")
        self.axisX.setTickCount(8)
        self.axisX.setLabelsFont(QFont("Arial", 8))
        self.axisX.setLabelsAngle(-45)

        # ✅ White for axis line, labels, title
        self.axisX.setLabelsBrush(QBrush(Qt.white))
        self.axisX.setTitleBrush(QBrush(Qt.white))
        self.axisX.setLinePen(QPen(Qt.white))

        # ✅ Light (20% white) grid lines
        grid_pen_x = QPen(QColor(255, 255, 255, 50))  # 20% opaque white
        self.axisX.setGridLinePen(grid_pen_x)

        # --- Axis Y ---
        self.axisY = QValueAxis()
        self.axisY.setTitleText("Price")
        self.axisY.setTickCount(10)
        self.axisY.setLabelsFont(QFont("Arial", 8))
        self.axisY.setRange(0, 100)

        # ✅ White for axis line, labels, title
        self.axisY.setLabelsBrush(QBrush(Qt.white))
        self.axisY.setTitleBrush(QBrush(Qt.white))
        self.axisY.setLinePen(QPen(Qt.white))

        # ✅ Light (20% white) grid lines
        grid_pen_y = QPen(QColor(255, 255, 255, 50))
        self.axisY.setGridLinePen(grid_pen_y)

        # Add axes
        self.chart.addAxis(self.axisX, Qt.AlignBottom)
        self.chart.addAxis(self.axisY, Qt.AlignLeft)

        self.chart_view = QChartView(self.chart)
        self.chart_view.setRenderHint(QPainter.Antialiasing)

        layout = QVBoxLayout()
        self.ui.GraphPlot.setLayout(layout)
        layout.addWidget(self.chart_view)

        # Default X range
        now = datetime.now(self.ist)
        self.axisX.setRange(
            QDateTime.fromMSecsSinceEpoch(int((now - timedelta(minutes=30)).timestamp() * 1000)),
            QDateTime.fromMSecsSinceEpoch(int((now + timedelta(minutes=30)).timestamp() * 1000))
        )


    def _setup_timer(self):
        """Set up timers for periodic updates"""
        # Main graph update timer (5 seconds)
        self.graph_timer = QTimer()
        self.graph_timer.setInterval(5000)  # 5 second updates
        self.graph_timer.timeout.connect(self._update_chart)
        self.graph_timer.start()
        
    def _payoff_timer(self):
        # Payoff chart update timer (different interval)
        self.payoff_timer = QTimer()
        self.payoff_timer.setInterval(10000)  # 10 second updates (or whatever interval you prefer)
        self.payoff_timer.timeout.connect(self._draw_payoff_chart)
        self.payoff_timer.start()

    def _wait_for_clients(self):
        """Wait for clients to be loaded before initializing data"""
        self._update_axes()  
        
        self.check_client_timer = QTimer()
        self.check_client_timer.setInterval(1000)  # Check every second
        self.check_client_timer.timeout.connect(self._check_client_status)
        self.check_client_timer.start()

    def _check_client_status(self):
        """Check if clients are loaded and ready"""
        if self._validate_clients():
            self.check_client_timer.stop()
            logger.log("INFO", "Clients loaded - initializing graph data")
            self._load_initial_data()
        else:
            logger.log("INFO", "Waiting for clients to load...")

    def _convert_to_ist_qdatetime(self, dt):
        """Convert datetime to IST-aware QDateTime"""
        if isinstance(dt, pd.Timestamp):
            dt = dt.to_pydatetime()
        
        if dt.tzinfo is None:
            # If naive datetime, assume it's IST
            dt = self.ist.localize(dt)
        else:
            # Convert to IST if it has timezone info
            dt = dt.astimezone(self.ist)
        
        # Convert to UTC for QDateTime (which uses UTC internally)
        utc_dt = dt.astimezone(pytz.UTC)
        return QDateTime.fromMSecsSinceEpoch(int(utc_dt.timestamp() * 1000))

    def _load_initial_data(self):
        """Load initial data after clients are ready"""
        try:
            plot_data_file = self._get_data_filename('sold_positions_data')

            if os.path.exists(plot_data_file):
                try:
                    df = pd.read_csv(plot_data_file, parse_dates=['DateTime'])
                    required_cols = {'DateTime', 'Symbol', 'SoldPrice', 'LTP', 'VWAP'}
                    if not required_cols.issubset(df.columns):
                        raise ValueError("CSV is missing required columns.")
                    
                    # Convert to IST timezone if not already
                    if df['DateTime'].dt.tz is None:
                        df['DateTime'] = df['DateTime'].dt.tz_localize(self.ist)
                    else:
                        df['DateTime'] = df['DateTime'].dt.tz_convert(self.ist)
                    
                    self.plot_data = df
                    self._clear_plot()
                    self._plot_historical_data()
                    self._load_historical_adjustments()
                    
                    # Only check for position mismatch if we actually have current positions
                    current_positions = self._get_current_positions()
                    if not current_positions.empty and not self._positions_match(current_positions):
                        reply = QMessageBox.question(
                            self.ui, 'Position Mismatch',
                            'Existing positions don\'t match current positions. Start fresh?',
                            QMessageBox.Yes | QMessageBox.No
                        )
                        if reply == QMessageBox.Yes:
                            self._clear_plot()
                            self._process_new_positions(current_positions)
                    else:
                        # File exists but no current positions - this is normal when market is closed
                        logger.log("INFO", "Loaded historical data - no current positions (market likely closed)")
                            
                except Exception as e:
                    logger.log("ERROR", f"Error loading plot data: {e}")
                    self.plot_data = pd.DataFrame(columns=['DateTime', 'Symbol', 'SoldPrice', 'LTP', 'VWAP', 'SLPrice'])
            else:
                # File doesn't exist - only process new positions if we have them
                current_positions = self._get_current_positions()
                if not current_positions.empty:
                    self._process_new_positions(current_positions)
                else:
                    # No file and no positions - just initialize empty
                    self.plot_data = pd.DataFrame(columns=['DateTime', 'Symbol', 'SoldPrice', 'LTP', 'VWAP', 'SLPrice'])
                    logger.log("INFO", "No data file and no current positions")
                    
        except Exception as e:
            logger.log("ERROR", f"Failed to load initial data: {e}")

    def _get_current_positions(self):
        """Get current positions from positions file"""
        positions_file = self._get_data_filename('positions')
        if not os.path.exists(positions_file):
            return pd.DataFrame()
        df = pd.read_csv(positions_file)
        return df[df['NetQty'] < 0]  # Only negative quantities

    def _positions_match(self, current_positions):
        """Check if current positions match existing plot data"""
        if self.plot_data.empty or current_positions.empty:
            return False
        return set(self.plot_data['Symbol'].unique()) == set(current_positions['Symbol'].unique())

    def _get_data_filename(self, file_type):
        """Generate standardized filename for data files"""
        main_app_dir = os.path.dirname(os.path.abspath(__file__))
        logs_dir = os.path.join(main_app_dir, "logs")
        date_str = datetime.now(self.ist).strftime('%Y-%m-%d')
        return os.path.join(logs_dir, f"{date_str}_{file_type}.csv")

    def _process_new_positions(self, positions_df):
        """Process new positions and initialize plot"""
        try:
            if positions_df.empty:
                logger.log("INFO", "No positions to process")
                return
                
            # Backup existing data file if it exists
            plot_data_file = self._get_data_filename('sold_positions_data')
            if os.path.exists(plot_data_file):
                try:
                    backup_file = plot_data_file.replace('.csv', f'_backup_{datetime.now(self.ist).strftime("%H%M%S")}.csv')
                    os.rename(plot_data_file, backup_file)
                    logger.log("INFO", f"Backed up existing plot data to: {backup_file}")
                except Exception as e:
                    logger.log("ERROR", f"Failed to backup plot data file: {e}")
            
            self.plot_data = pd.DataFrame(columns=['DateTime', 'Symbol', 'SoldPrice', 'LTP', 'VWAP', 'SLPrice'])
            current_time = datetime.now(self.ist)
            
            if not self._validate_clients():
                logger.log("WARNING", "No active client found for graph data")
                return
                
            # Add safety check for clients
            if not hasattr(self.ui, 'client_manager') or not self.ui.client_manager.clients:
                logger.log("WARNING", "Client manager not available")
                return
                
            # Additional safety check
            if len(self.ui.client_manager.clients) == 0:
                logger.log("WARNING", "No clients available in client manager")
                return
                
            client = self.ui.client_manager.clients[0][2]
            
            successful_entries = 0
            for _, row in positions_df.iterrows():
                try:
                    symbol = row.get('Symbol', 'Unknown')
                    token = row.get('Token', '')
                    
                    if not symbol or not token:
                        logger.log("WARNING", f"Skipping position with missing symbol or token: {row}")
                        continue
                    
                    ltp = self._get_ltp(client, token)
                    if ltp is None:
                        logger.log("WARNING", f"Could not get LTP for {symbol}, skipping")
                        continue
                        
                    vwap = self._get_vwap(client, token, symbol)
                    
                    # Calculate SL price first
                    sl_price = self._calculate_sl_price(symbol, row.get('SellPrice', 0))
                    if sl_price is None:
                        logger.log("WARNING", f"Could not calculate SL price for {symbol}")
                        continue

                    new_entry = {
                        'DateTime': current_time,
                        'Symbol': symbol,
                        'SoldPrice': row.get('SellPrice', 0),
                        'LTP': ltp,
                        'VWAP': vwap,
                        'SLPrice': sl_price  # Add SL price to the data
                    }
                    
                    self.plot_data = pd.concat([self.plot_data, pd.DataFrame([new_entry])], ignore_index=True)
                    self._create_series(symbol, row.get('SellPrice', 0))
                    
                    # Update SL series with the calculated price
                    self._update_sl_series(symbol, sl_price)
                    
                    successful_entries += 1
                    
                except Exception as e:
                    logger.log("ERROR", f"Error processing position {row.get('Symbol', 'Unknown')}: {e}")
                    continue
                    
            if successful_entries > 0:
                self._save_data()
                self._plot_historical_data()
                logger.log("INFO", f"Successfully processed {successful_entries} positions")
            else:
                logger.log("WARNING", "No positions were successfully processed")
            
        except Exception as e:
            logger.log("ERROR", f"Failed to process new positions: {e}")

    def _clear_plot(self):
        """Clear all series and legend from the chart"""
        # Remove all series
        self.chart.removeAllSeries()
        
        # Clear legend items
        legend = self.chart.legend()
        if legend:
            legend.hide()  # Hide the legend first
            legend.setVisible(True)  # Reset the legend
        
        # Clear our internal tracking
        self.series = {'sold': {}, 'ltp': {}, 'sl': {}}
        self.price_labels = {'sold': {}, 'ltp': {}, 'sl': {}}
        
        # Remove any remaining items from the scene
        for item in self.chart.scene().items():
            if isinstance(item, QGraphicsSimpleTextItem):
                self.chart.scene().removeItem(item)

    def _plot_historical_data(self):
        """Plot all historical data"""
        if self.plot_data.empty:
            return

        for symbol, group in self.plot_data.groupby('Symbol'):
            if symbol not in self.series['sold']:
                # Create series with initial price
                initial_price = group['SoldPrice'].iloc[0]
                self._create_series(symbol, initial_price)

            for _, row in group.iterrows():
                # Use our conversion helper
                ist_dt = self._convert_to_ist_qdatetime(row['DateTime'])
                timestamp = ist_dt.toMSecsSinceEpoch()
                
                self.series['sold'][symbol].append(timestamp, row['SoldPrice'])
                self.series['ltp'][symbol].append(timestamp, row['LTP'])
                self._update_label(symbol, 'sold', row['SoldPrice'])
                self._update_label(symbol, 'ltp', row['LTP'])
                
                # Use stored SL price from CSV if available
                if pd.notna(row['SLPrice']):
                    sl_price = row['SLPrice']
                    # Update SL series with the correct time range
                    self._update_sl_series(symbol, sl_price)
                else:
                    # Fallback to calculation if not in CSV
                    sl_price = self._calculate_sl_price(symbol, row['SoldPrice'])
                    if sl_price is not None:
                        self._update_sl_series(symbol, sl_price)

        self._update_axes()

    def _update_chart(self):
        """Update chart with latest data - now detects trail updates"""
        if not self._validate_clients():
            logger.log("INFO", "Skipping chart update - no clients available")
            return

        try:
            current_positions = self._get_current_positions()
            if current_positions.empty:
                return

            client = self.ui.client_manager.clients[0][2]
            current_time = datetime.now(self.ist)
            new_data = []
            
            for _, row in current_positions.iterrows():
                ltp = self._get_ltp(client, row['Token'])
                if ltp is None:
                    continue

                # Calculate SL price
                sl_price = self._calculate_sl_price(row['Symbol'], row['SellPrice'])
                if sl_price is None:
                    logger.log("WARNING", f"Could not calculate SL price for {row['Symbol']}")
                    continue

                new_entry = {
                    'DateTime': current_time,
                    'Symbol': row['Symbol'],
                    'SoldPrice': row['SellPrice'],
                    'LTP': ltp,
                    'VWAP': self._get_vwap(client, row['Token'], row['Symbol']),
                    'SLPrice': sl_price
                }
                new_data.append(new_entry)

                if row['Symbol'] not in self.series['sold']:
                    self._create_series(row['Symbol'], row['SellPrice'])
                    # SL series will be created and updated in _create_series

                # Use our conversion helper
                ist_dt = self._convert_to_ist_qdatetime(current_time)
                timestamp = ist_dt.toMSecsSinceEpoch()
                
                # Update sold price series
                self.series['sold'][row['Symbol']].append(timestamp, row['SellPrice'])
                self._update_label(row['Symbol'], 'sold', row['SellPrice'])
                
                # Update LTP series
                self.series['ltp'][row['Symbol']].append(timestamp, ltp)
                self._update_label(row['Symbol'], 'ltp', ltp)
                
                # NEW: Check if this is a trail update by comparing with state file
                current_sl_price = None
                if self.series['sl'][row['Symbol']].count() > 0:
                    current_sl_price = self.series['sl'][row['Symbol']].at(0).y()
                
                # Get current SL from strategy state file for comparison
                state_sl_price = self._get_current_sl_from_state(row['Symbol'])
                
                is_trail_update = False
                if (state_sl_price is not None and 
                    current_sl_price is not None and 
                    abs(state_sl_price - current_sl_price) > 0.01):
                    # Use the state file SL price (trailed value)
                    sl_price = state_sl_price
                    is_trail_update = True
                    logger.log("INFO", f"Detected trail update for {row['Symbol']}: {current_sl_price:.2f} -> {sl_price:.2f}")
                
                # Only update SL if it's a new position or SL price has changed
                if (current_sl_price is None or 
                    abs(current_sl_price - sl_price) > 0.01 or 
                    is_trail_update):
                    self._update_sl_series(row['Symbol'], sl_price, is_trail_update)

            if new_data:
                new_df = pd.DataFrame(new_data)
                self.plot_data = pd.concat([self.plot_data, new_df], ignore_index=True)
                self.plot_data = self.plot_data.drop_duplicates(subset=['Symbol', 'DateTime'], keep='last')
                self._save_data()
                self._update_axes()
                
        except Exception as e:
            logger.log("ERROR", f"Chart update error: {e}")

    def _update_axes(self):
        """Update axis ranges based on current data with buffer for SL lines"""
        if self.plot_data.empty:
            # If no data, set reasonable default time range
            now = datetime.now(self.ist)
            self.axisX.setRange(
                QDateTime.fromMSecsSinceEpoch(int((now - timedelta(minutes=30)).timestamp() * 1000)),
                QDateTime.fromMSecsSinceEpoch(int((now + timedelta(minutes=30)).timestamp() * 1000))
            )
            self.axisY.setRange(0, 100)
            return

        # --- Y-axis: use min/max prices from data including SL prices ---
        min_price = min(self.plot_data[['SoldPrice', 'LTP']].min())
        max_price = max(self.plot_data[['SoldPrice', 'LTP']].max())
        
        # Include SL prices in range calculation if available
        if 'SLPrice' in self.plot_data.columns and not self.plot_data['SLPrice'].isna().all():
            sl_min = self.plot_data['SLPrice'].min()
            sl_max = self.plot_data['SLPrice'].max()
            min_price = min(min_price, sl_min)
            max_price = max(max_price, sl_max)

        # Always start Y from 0
        min_price = max(0, min_price)  # Ensure we don't go below 0
        
        # Add generous buffer to ensure SL lines are visible
        price_range = max_price - min_price
        if price_range == 0:  # Handle case where all prices are the same
            price_range = max_price * 0.2 if max_price > 0 else 10
        
        price_padding = max(price_range * 0.15, 5)  # At least 5 points padding
        
        # Round Y-axis values to nice intervals
        min_y = self._round_to_nice_interval(min_price - price_padding, "floor")
        max_y = self._round_to_nice_interval(max_price + price_padding, "ceil")
        
        self.axisY.setRange(min_y, max_y)

        # --- X-axis strictly from file times, in IST ---
        min_time = self.plot_data['DateTime'].min()
        max_time = self.plot_data['DateTime'].max()
        time_padding = timedelta(minutes=5)

        # Convert to QDateTime using our helper
        min_qdt = self._convert_to_ist_qdatetime(min_time - time_padding)
        max_qdt = self._convert_to_ist_qdatetime(max_time + time_padding)
        
        # Ensure we have valid datetime range
        if min_qdt.isValid() and max_qdt.isValid() and min_qdt < max_qdt:
            self.axisX.setRange(min_qdt, max_qdt)
        else:
            # Fallback to current time range
            now = datetime.now(self.ist)
            self.axisX.setRange(
                QDateTime.fromMSecsSinceEpoch(int((now - timedelta(minutes=30)).timestamp() * 1000)),
                QDateTime.fromMSecsSinceEpoch(int((now + timedelta(minutes=30)).timestamp() * 1000))
            )

    def _get_symbol_color(self, symbol):
        """Return a distinct color for each symbol (stable across runs)."""
        if not hasattr(self, "_symbol_colors"):
            self._symbol_colors = {}  # cache assigned colors
            self._next_color_index = 0

        # Already assigned? reuse it
        if symbol in self._symbol_colors:
            return self._symbol_colors[symbol]

        # Predefined distinct colors
        color_palette = [
            QColor("#1f77b4"),  # Blue
            QColor("#ff7f0e"),  # Orange
            QColor("#2ca02c"),  # Green
            QColor("#d62728"),  # Red
            QColor("#9467bd"),  # Purple
            QColor("#8c564b"),  # Brown
            QColor("#e377c2"),  # Pink
            QColor("#7f7f7f"),  # Gray
            QColor("#bcbd22"),  # Olive
            QColor("#17becf"),  # Teal
        ]

        # Pick next available color
        if self._next_color_index < len(color_palette):
            color = color_palette[self._next_color_index]
        else:
            # fallback HSV generation
            hue = int(360 * (self._next_color_index % 20) / 20)
            color = QColor.fromHsv(hue, 200, 220)

        # Store and increment index
        self._symbol_colors[symbol] = color
        self._next_color_index += 1

        return color


    def _create_series(self, symbol, initial_price):
        """Create new series for a symbol with consistent color across its lines."""

        # Pick distinct color for this symbol
        symbol_color = self._get_symbol_color(symbol)

        # --- Sold series (solid line, width 1) ---
        sold_series = QLineSeries()
        sold_series.setName(f"{symbol} Sold")
        sold_pen = QPen(symbol_color, 2)
        sold_pen.setStyle(Qt.SolidLine)
        sold_series.setPen(sold_pen)

        # --- LTP series (dotted line, width 1) ---
        ltp_series = QLineSeries()
        ltp_series.setName(f"{symbol} LTP")
        ltp_pen = QPen(symbol_color, 2)
        ltp_pen.setStyle(Qt.DotLine)
        ltp_series.setPen(ltp_pen)

        # --- SL series (dashed line, width 1) ---
        sl_series = QLineSeries()
        sl_series.setName(f"{symbol} SL")
        sl_pen = QPen(symbol_color, 2)
        sl_pen.setStyle(Qt.DashLine)
        sl_series.setPen(sl_pen)

        # Add to chart + attach axes
        for series in (sold_series, ltp_series, sl_series):
            self.chart.addSeries(series)
            series.attachAxis(self.axisX)
            series.attachAxis(self.axisY)

        # Store references
        self.series['sold'][symbol] = sold_series
        self.series['ltp'][symbol] = ltp_series
        self.series['sl'][symbol] = sl_series

        # Set initial SL price
        sl_price = self._calculate_sl_price(symbol, initial_price)
        if sl_price is not None:
            self._update_sl_series(symbol, sl_price)



    def _update_label(self, symbol, line_type, price):
        """Update price label for a series with same color as the symbol lines."""
        if symbol not in self.series[line_type] or self.series[line_type][symbol].count() == 0:
            return

        last_point = self.series[line_type][symbol].at(self.series[line_type][symbol].count() - 1)

        if symbol not in self.price_labels[line_type]:
            label = QGraphicsSimpleTextItem()
            label.setFont(QFont("Arial", 8))
            self.chart.scene().addItem(label)
            self.price_labels[line_type][symbol] = label

        label_item = self.price_labels[line_type][symbol]
        symbol_color = self._get_symbol_color(symbol)
        label_text = f"{symbol} - {line_type.upper()} - {price:.2f}"
        y_offsets = {'sold': -30, 'ltp': -15, 'sl': 0}

        self._place_label(
            label_item,
            label_text,
            symbol_color,
            QPointF(last_point.x(), last_point.y()),
            x_offset=5,
            y_offset=y_offsets.get(line_type, 0)
        )




    def _get_vwap(self, client, token, symbol=None):
        """Get VWAP for a token with caching and enhanced error handling"""
        try:
            if not client or not token:
                logger.log("WARNING", f"Invalid client or token: client={client}, token={token}")
                return None
                
            now = time.time()
            cache_key = f"{token}_vwap"
            if cache_key in symbol_cache and now - symbol_cache[cache_key]['timestamp'] < 300:
                return symbol_cache[cache_key]['vwap']

            current_time = datetime.now(self.ist)
            #current_time = datetime.now(self.ist) - timedelta(days=1)   #Testing 
            market_open = current_time.replace(hour=9, minute=15, second=0, microsecond=0)
            market_close = current_time.replace(hour=15, minute=30, second=0, microsecond=0)

            if current_time < market_open:
                market_open -= timedelta(days=1)
                market_close -= timedelta(days=1)

            ret = client.get_time_price_series(
                exchange='NFO', token=str(token),
                starttime=int(market_open.timestamp()),
                endtime=int(market_close.timestamp()),
                interval=5
            )

            if ret and isinstance(ret, list) and len(ret) > 0:
                vwap = float(ret[-1].get('intvwap', 0))
                symbol_cache[cache_key] = {'vwap': vwap, 'timestamp': now, 'symbol': symbol}
                return vwap
            
            logger.log("WARNING", f"Could not get VWAP for {symbol or token}")
            return None
            
        except Exception as e:
            logger.log("ERROR", f"VWAP Error for {symbol or token}: {str(e)}")
            return None

    def _get_ltp(self, client, token):
        """Get LTP for a token with enhanced error handling"""
        try:
            if not client or not token:
                logger.log("WARNING", f"Invalid client or token: client={client}, token={token}")
                return None
                
            quote = client.get_quotes('NFO', str(token))
            if quote and quote.get('stat') == 'Ok' and 'lp' in quote:
                return float(quote['lp'])
            else:
                logger.log("WARNING", f"Invalid quote response for token {token}: {quote}")
                return None
        except Exception as e:
            logger.log("ERROR", f"Error getting LTP for token {token}: {str(e)}")
            return None
            
    def load_graph_data_from_file(self):
        """
        Open file dialog to load CSV data for plotting.
        Plots data using the actual timestamps from the file.
        """
        try:
            options = QFileDialog.Options()
            file_path, _ = QFileDialog.getOpenFileName(
                self.ui,
                "Select Graph Data File",
                "",
                "CSV Files (*.csv);;All Files (*)",
                options=options
            )
            
            if file_path:
                logger.log("INFO", f"Loading graph data from file: {file_path}")
                df = pd.read_csv(file_path, parse_dates=['DateTime'])

                required_cols = {'DateTime', 'Symbol', 'LTP'}
                if not required_cols.issubset(df.columns):
                    QMessageBox.warning(self.ui, "Missing Columns",
                        f"File must contain columns: {', '.join(required_cols)}")
                    return

                # Fill missing optional columns
                for col in ['VWAP', 'SoldPrice', 'SLPrice']:
                    if col not in df.columns:
                        df[col] = None

                # Convert to IST timezone if not already
                if df['DateTime'].dt.tz is None:
                    df['DateTime'] = df['DateTime'].dt.tz_localize(self.ist)
                else:
                    df['DateTime'] = df['DateTime'].dt.tz_convert(self.ist)

                self.plot_data = df
                self._clear_plot()
                self._plot_historical_data()
                
                # Use the existing _update_axes() function
                self._update_axes()

                QMessageBox.information(self.ui, "Success", 
                    "Graph data loaded successfully with historical timestamps.")
                logger.log("INFO", f"Graph data loaded with historical timestamps: {file_path}")
            else:
                logger.log("INFO", "File load canceled by user.")
        
        except Exception as e:
            logger.log("ERROR", f"Failed to load graph data: {e}")
            QMessageBox.critical(self.ui, "Load Error", f"Could not load file:\n{str(e)}")
            
    def _load_historical_adjustments(self):
        """Load historical adjustment values from CSV"""
        try:
            # Get the logs directory path
            main_app_dir = os.path.dirname(os.path.abspath(__file__))
            logs_dir = os.path.join(main_app_dir, "logs")
            
            # Create filename with current date
            date_str = datetime.now(self.ist).strftime('%Y-%m-%d')
            csv_file = os.path.join(logs_dir, f"{date_str}_adjustment_values.csv")
            
            if os.path.exists(csv_file):
                df = pd.read_csv(csv_file, parse_dates=['DateTime'])
                
                if not df.empty:
                    # Get the latest entry
                    latest = df.iloc[-1]
                    
                    # Update UI fields if they're empty
                    if not self.ui.SpotPriceQLineEdit.text():
                        self.ui.SpotPriceQLineEdit.setText(f"{latest['SpotPrice']:.2f}")
                    
                    if not self.ui.LowerRangeQLineEdit.text():
                        self.ui.LowerRangeQLineEdit.setText(f"{latest['LowerRange']:.2f}")
                    
                    if not self.ui.HigherRangeQLineEdit.text():
                        self.ui.HigherRangeQLineEdit.setText(f"{latest['HigherRange']:.2f}")
                    
                    logger.log("INFO", f"Loaded historical adjustment values from {csv_file}")
                    
        except Exception as e:
            logger.log("ERROR", f"Failed to load historical adjustments: {str(e)}")            
    
    def calculate_adjustment_points(self):
        """Calculate adjustments with priority to manual spot price input"""
        try:
            # Get range values
            try:
                lower_range = float(self.ui.LowerRangeQLineEdit.text())
                higher_range = float(self.ui.HigherRangeQLineEdit.text())
            except ValueError:
                raise ValueError("Please enter valid numbers for both range values")

            if higher_range <= lower_range:
                raise ValueError("Higher range must be greater than lower range")

            # Determine price source
            manual_spot_text = self.ui.SpotPriceQLineEdit.text().strip()
            if manual_spot_text:
                self.calculation_price = float(manual_spot_text)
                source = "Manual Entry"
            elif hasattr(self, '_spot_price_raw') and self._spot_price_valid:
                self.calculation_price = float(self._spot_price_raw) - 80
                source = "Running Spot (Raw - 80)"
                self.ui.SpotPriceQLineEdit.setText(f"{self.calculation_price:.2f}")
            else:
                raise ValueError("No valid price source available")

            # Calculate adjustments if market going up or 1st time
            adjustment = (higher_range - self.calculation_price) / 3
            
            # Calculate adjustments if market going down  
            #adjustment = (self.calculation_price - lower_range) / 3
            
            ce_adjustment = self.calculation_price - adjustment
            pe_adjustment = self.calculation_price + adjustment

            # Calculate differences
            ce_diff = ce_adjustment - lower_range
            pe_diff = higher_range - pe_adjustment

            # Set UI text with all calculated values
            self.ui.CESellingAdjustment.setText(
                f"Till BreakEven: {ce_diff:.2f} | "
                f"CE Adj: {ce_adjustment:.2f} "
                f"(Δ: {adjustment:.2f})"
            )

            self.ui.PESellingAdjustment.setText(
                f"Δ: {adjustment:.2f} "
                f"(PE Adj: {pe_adjustment:.2f}) | "
                f"Till BreakEven: {pe_diff:.2f}"
            )

            # Store values for payoff chart
            self._payoff_values = {
                'lower_range': lower_range,
                'higher_range': higher_range,
                'ce_adj': ce_adjustment,
                'pe_adj': pe_adjustment,
                'current_price': self.calculation_price
            }

            # Save to CSV file
            self._save_adjustment_values(
                spot_price=self.calculation_price,
                lower_range=lower_range,
                higher_range=higher_range,
                ce_adjustment=ce_adjustment,
                pe_adjustment=pe_adjustment,
                adjustment_value=adjustment,
                ce_diff=ce_diff,
                pe_diff=pe_diff,
                source=source
            )

            self._draw_payoff_chart()

        except Exception as e:
            logger.log("ERROR", f"Failed to calculate adjustments: {str(e)}")
            self.ui.CESellingAdjustment.clear()
            self.ui.PESellingAdjustment.clear()

    def _save_adjustment_values(self, spot_price, lower_range, higher_range, ce_adjustment, 
                              pe_adjustment, adjustment_value, ce_diff, pe_diff, source):
        """Save adjustment values to CSV file in logs folder"""
        try:
            # Get the logs directory path
            main_app_dir = os.path.dirname(os.path.abspath(__file__))
            logs_dir = os.path.join(main_app_dir, "logs")
            
            # Create logs directory if it doesn't exist
            os.makedirs(logs_dir, exist_ok=True)
            
            # Create filename with current date
            date_str = datetime.now(self.ist).strftime('%Y-%m-%d')
            csv_file = os.path.join(logs_dir, f"{date_str}_adjustment_values.csv")
            
            # Prepare data to save
            data = {
                'DateTime': [datetime.now(self.ist)],
                'SpotPrice': [spot_price],
                'LowerRange': [lower_range],
                'HigherRange': [higher_range],
                'CEAdjustment': [ce_adjustment],
                'PEAdjustment': [pe_adjustment],
                'AdjustmentValue': [adjustment_value],
                'CEDifference': [ce_diff],
                'PEDifference': [pe_diff],
                'Source': [source]
            }
            
            df = pd.DataFrame(data)
            
            # Write to CSV - append if file exists, create new if not
            if os.path.exists(csv_file):
                df.to_csv(csv_file, mode='a', header=False, index=False)
            else:
                df.to_csv(csv_file, index=False)
                
            logger.log("INFO", f"Saved adjustment values to {csv_file}")
            
        except Exception as e:
            logger.log("ERROR", f"Failed to save adjustment values: {str(e)}")

    def _setup_spot_timer(self):
        """Set up timer for periodic spot price updates"""
        self.spot_timer = QTimer()
        self.spot_timer.setInterval(10000)  # 10 seconds
        self.spot_timer.timeout.connect(self._update_spot_price)
        self.spot_timer.start()
        
    def _update_spot_price(self):
        """Update the spot price from NIFTY futures"""
        try:
            if not os.path.exists("NFO_symbols.txt"):
                raise FileNotFoundError("NFO_symbols.txt not found")

            df = pd.read_csv("NFO_symbols.txt")
            df = df[(df["Instrument"].str.strip() == "FUTIDX") & 
                (df["Symbol"].str.strip() == "NIFTY")]
            
            if df.empty:
                raise ValueError("No futures data found for NIFTY")
            
            token = str(df.iloc[0]['Token'])
            if not self._validate_clients():
                raise ValueError("No active client available")
                
            client = self.ui.client_manager.clients[0][2]
            #quote = client.get_quotes('NFO', token)  ##amiya
            quote = client.get_quotes('NSE', '26000')

            if quote and quote.get('stat') == 'Ok' and 'lp' in quote:
                spot_price = float(quote['lp'])
                self._spot_price_raw = spot_price
                self._spot_price_valid = True
                self.update_running_spot()
            else:
                raise ValueError(f"Invalid spot quote: {quote}")
                
        except Exception as e:
            logger.log("ERROR", f"Spot price update error: {e}")
            self._spot_price_valid = False
            self.ui.RunningSpot.setText("Updating...")
            
    def update_running_spot(self):
        """Update the RunningSpot label with raw spot price"""
        try:
            if self._spot_price_valid:
                adjusted_price = self._spot_price_raw
                self.ui.RunningSpot.setText(f"Nifty: {adjusted_price:.2f}")
                self._check_adjustment_proximity(adjusted_price)
            else:
                self.ui.RunningSpot.setText("Trying in next 10 sec")
        except Exception as e:
            logger.log("ERROR", f"Running spot update error: {e}")
            self.ui.RunningSpot.setText("Update error")
            
    def _check_adjustment_proximity(self, current_price):
        """Check if current price is near adjustment points"""
        try:
            ce_adj_text = self.ui.CESellingAdjustment.text().strip()
            pe_adj_text = self.ui.PESellingAdjustment.text().strip()
            
            # Skip if fields are empty or contain non-numeric values
            if not ce_adj_text or not pe_adj_text:
                return
                
            try:
                ce_adj = float(ce_adj_text)
                pe_adj = float(pe_adj_text)
            except ValueError:
                return  # Skip if conversion fails
                
            threshold = 15
            
            if abs(current_price - ce_adj) <= threshold:
                #message = "CE Selling Time as part of Adjustment"
                #logger.log("INFO", message)
                try:
                    winsound.Beep(1000, 200)
                except:
                    pass
                    
            elif abs(current_price - pe_adj) <= threshold:
                #message = "PE Selling Time as part of Adjustment"
                #logger.log("INFO", message)
                try:
                    winsound.Beep(800, 200)
                except:
                    pass
        except Exception as e:
            logger.log("ERROR", f"Proximity check error: {e}")                
            
    def _validate_clients(self):
        return hasattr(self.ui, 'client_manager') and bool(self.ui.client_manager.clients)
        
    def clear_graph_and_fields(self):
        """Clear the graph and reset all input fields, with backup of data file"""
        try:
            # Backup existing data file if it exists
            plot_data_file = self._get_data_filename('sold_positions_data')
            if os.path.exists(plot_data_file):
                try:
                    backup_file = plot_data_file.replace('.csv', f'_backup_{datetime.now(self.ist).strftime("%H%M%S")}.csv')
                    os.rename(plot_data_file, backup_file)
                    logger.log("INFO", f"Backed up existing plot data to: {backup_file}")
                except Exception as e:
                    logger.log("ERROR", f"Failed to backup plot data file: {e}")
                    QMessageBox.warning(
                        self.ui,
                        "Backup Failed",
                        f"Could not backup data file:\n{str(e)}\nProceeding with clear operation anyway."
                    )

            # Clear the graph completely
            self._clear_plot()
            self.plot_data = pd.DataFrame(columns=['DateTime', 'Symbol', 'SoldPrice', 'LTP', 'VWAP'])
            
            # Clear input fields
            self.ui.SpotPriceQLineEdit.clear()
            self.ui.LowerRangeQLineEdit.clear()
            self.ui.HigherRangeQLineEdit.clear()
            self.ui.CESellingAdjustment.clear()
            self.ui.PESellingAdjustment.clear()
            
            # Reset axes to default ranges
            now = datetime.now(self.ist)
            self.axisX.setRange(
                QDateTime.fromMSecsSinceEpoch(int((now - timedelta(minutes=30)).timestamp() * 1000)),
                QDateTime.fromMSecsSinceEpoch(int((now + timedelta(minutes=30)).timestamp() * 1000))
            )
            self.axisY.setRange(0, 100)
            
            # Show message to reload data
            QMessageBox.information(
                self.ui, 
                "Graph Cleared",
                "The graph has been completely cleared. A backup of the data was created.\n"
                "Please load data again using the 'Load Graph Data' button."
            )
            
            logger.log("INFO", "Graph completely cleared including legend")
        except Exception as e:
            logger.log("ERROR", f"Error clearing graph: {e}")
            QMessageBox.critical(
                self.ui,
                "Error",
                f"Could not clear graph:\n{str(e)}"
            )     
            
    def _save_data(self):
        """Save plot data to CSV file"""
        try:
            file_path = self._get_data_filename('sold_positions_data')
            os.makedirs(os.path.dirname(file_path), exist_ok=True)
            self.plot_data.to_csv(file_path, index=False)
        except Exception as e:
            logger.log("ERROR", f"Failed to save data: {e}")

    def _draw_payoff_chart(self, phases=5):
        """Draws the payoff chart using stored values"""
        try:
            if not hasattr(self, '_payoff_values'):
                #logger.log("WARNING", "No payoff values available")
                return False

            # Get stored values
            vals = self._payoff_values
            lower_range = vals['lower_range']
            higher_range = vals['higher_range']
            ce_adj = vals['ce_adj']
            pe_adj = vals['pe_adj']
            current_price = vals['current_price']
            
            try:
                threshold = 15
                if abs(self._spot_price_raw - ce_adj) <= threshold:
                    #message = f"⚠ Current Price {self._spot_price_raw:.2f} is near CE Adjustment ({ce_adj:.2f})"
                    #logger.log("INFO", message)
                    winsound.Beep(1000, 300)
                    #QMessageBox.information(self.ui, "CE Adjustment Alert", message)
                elif abs(self._spot_price_raw - pe_adj) <= threshold:
                    #message = f"⚠ Current Price {self._spot_price_raw:.2f} is near PE Adjustment ({pe_adj:.2f})"
                    #logger.log("INFO", message)
                    winsound.Beep(800, 300)
                    #QMessageBox.information(self.ui, "PE Adjustment Alert", message)
            except Exception as e:
                logger.log("ERROR", f"Adjustment proximity check failed: {e}")

            
            # Calculate distance from spot to adjustments
            if hasattr(self, '_spot_price_raw') and self._spot_price_valid:
                ce_distance = self._spot_price_raw - ce_adj
                pe_distance = pe_adj - self._spot_price_raw
                adj_points_text = (
                    f"{ce_distance:.2f} Points to CE Adjustment and "
                    f"{pe_distance:.2f} Points to PE Adjustment"
                )
                self.ui.AdjPointsFromSpot.setText(adj_points_text)
            else:
                self.ui.AdjPointsFromSpot.setText("Spot price unavailable")

            # Initialize chart
            chart = QChart()
            chart.setTitle("Payoff Chart")
            chart.setBackgroundBrush(QBrush(QColor(200, 192, 193)))
            chart.legend().setVisible(True)
            chart.legend().setAlignment(Qt.AlignBottom)

            # Create axes
            axisX = QValueAxis()
            axisY = QValueAxis()
            chart.addAxis(axisX, Qt.AlignBottom)
            chart.addAxis(axisY, Qt.AlignLeft)

            # Calculate total premium
            total_premium = 0
            try:
                positions_file = self._get_data_filename('positions')
                if os.path.exists(positions_file):
                    df = pd.read_csv(positions_file)
                    short_positions = df[df['NetQty'] < 0]
                    for _, row in short_positions.iterrows():
                        if 'C' in row['Symbol'] or 'P' in row['Symbol']:
                            total_premium += abs(row['NetQty']) * row['SellPrice']
            except Exception as e:
                logger.log("ERROR", f"Error calculating premium: {str(e)}")
                total_premium = 0

            # Set axis ranges
            min_x = min(lower_range, current_price, ce_adj) - 200
            max_x = max(higher_range, current_price, pe_adj) + 200
            axisX.setRange(min_x, max_x)
            axisX.setLabelFormat("%.0f")

            min_y = -total_premium * 1.5 if total_premium > 0 else -10000
            max_y = total_premium * 2.5 if total_premium > 0 else 10000
            axisY.setRange(min_y, max_y)

            # Reference lines - including both calculation price and live spot price
            reference_points = [
                ('Calc Price', current_price, Qt.black, Qt.SolidLine, 3),
                ('Live Spot', self._spot_price_raw if hasattr(self, '_spot_price_raw') and self._spot_price_valid else None, 
                 Qt.blue, Qt.DashLine, 3),
                ('Lower Range', lower_range, Qt.red, Qt.DashLine, 2),
                ('Higher Range', higher_range, Qt.red, Qt.DashLine, 2),
                ('CE Adj', ce_adj, QColor(255, 165, 0), Qt.DashLine, 2),
                ('PE Adj', pe_adj, QColor(255, 165, 0), Qt.DashLine, 2)
            ]

            # Draw reference lines
            for name, value, color, style, width in reference_points:
                if value is None:
                    continue  # Skip if no live spot price available
                    
                if (phases >= 4 and name in ['Lower Range', 'Higher Range']) or \
                   (phases >= 5 and name in ['CE Adj', 'PE Adj']) or \
                   (phases >= 1 and name in ['Calc Price', 'Live Spot']):
                    line = QLineSeries()
                    line.setName(f"{name}: {value:.2f}")
                    line.append(value, min_y)
                    line.append(value, max_y)
                    line.setPen(QPen(color, width, style))
                    chart.addSeries(line)
                    line.attachAxis(axisX)
                    line.attachAxis(axisY)

            # Add zero line
            if phases >= 2:
                zero_line = QLineSeries()
                zero_line.setName("Zero Line")
                zero_line.append(min_x, 0)
                zero_line.append(max_x, 0)
                zero_line.setPen(QPen(Qt.black, 1, Qt.DashLine))
                chart.addSeries(zero_line)
                zero_line.attachAxis(axisX)
                zero_line.attachAxis(axisY)

            # Add premium line
            if phases >= 3 and total_premium > 0:
                premium_line = QLineSeries()
                premium_line.setName(f"Premium: {total_premium:.2f}")
                premium_line.append(min_x, total_premium)
                premium_line.append(max_x, total_premium)
                premium_line.setPen(QPen(QColor(0, 102, 102), 2, Qt.DashLine)) 
                chart.addSeries(premium_line)
                premium_line.attachAxis(axisX)
                premium_line.attachAxis(axisY)

            # Finalize chart
            chart_view = QChartView(chart)
            chart_view.setRenderHint(QPainter.Antialiasing)

            # Update UI
            if hasattr(self, 'payoff_chart_view'):
                self.ui.PayOffGraph.layout().removeWidget(self.payoff_chart_view)
                self.payoff_chart_view.deleteLater()

            if self.ui.PayOffGraph.layout() is None:
                self.ui.PayOffGraph.setLayout(QVBoxLayout())

            self.ui.PayOffGraph.layout().addWidget(chart_view)
            self.payoff_chart_view = chart_view

            # Delay label placement until render is complete
            QTimer.singleShot(100, lambda: self._add_payoff_labels(
                chart_view, phases, current_price, lower_range, higher_range, ce_adj, pe_adj, total_premium))

            return True

        except Exception as e:
            logger.log("ERROR", f"Payoff chart failed: {str(e)}")
            return False

    def _add_vertical_label(self, chart_view, price, text, color):
        """Adds a label at the top of a vertical line at a given price."""
        try:
            chart = chart_view.chart()
            axisY = chart.axisY()
            if not axisY:
                return
            point = chart.mapToPosition(QPointF(price, axisY.max()))
            label = QGraphicsSimpleTextItem(text)
            label.setPos(point.x() - 30, point.y() + 5)  # adjust -30 as needed
            label.setBrush(QBrush(color))
            label.setFont(QFont("Arial", 8, QFont.Bold))
            chart_view.scene().addItem(label)
        except Exception as e:
            logger.log("ERROR", f"Failed to add label at {price}: {str(e)}")

    def _add_payoff_labels(self, chart_view, phases, current_price, lower_range, higher_range, ce_adj, pe_adj, total_premium):
        """Places all labels on the chart after it's fully rendered."""
        if not chart_view or not chart_view.scene():
            return

        if phases >= 1:
            self._add_vertical_label(chart_view, current_price, f"{current_price:.2f}", Qt.black)

            # Add Live Spot label if valid
            if hasattr(self, '_spot_price_raw') and self._spot_price_valid:
                self._add_vertical_label(chart_view, self._spot_price_raw, f"{self._spot_price_raw:.2f}", Qt.blue)

        if phases >= 4:
            self._add_vertical_label(chart_view, lower_range, f"{lower_range:.2f}", Qt.black)
            self._add_vertical_label(chart_view, higher_range, f"{higher_range:.2f}", Qt.black)

        if phases >= 5:
            self._add_vertical_label(chart_view, ce_adj, f"{ce_adj:.2f}", Qt.black)
            self._add_vertical_label(chart_view, pe_adj, f"{pe_adj:.2f}", Qt.black)

        if phases >= 3 and total_premium > 0:
            self._add_vertical_label(chart_view, chart_view.chart().axisX().min() + 50,
                                     f"Premium: {total_premium:.2f}", QColor(0, 102, 102))
                                     
                                     
    def _calculate_sl_price(self, symbol, entry_price):
        """Calculate SL price based on symbol type and entry price"""
        try:
            if 'CE' in symbol:
                # For CE: entry_price * 1.20 rounded up to nearest 0.05
                sl_price = math.ceil(entry_price * 1.20 * 20) / 20
            elif 'PE' in symbol:
                # For PE: entry_price * 1.20 rounded up to nearest 0.05
                sl_price = math.ceil(entry_price * 1.20 * 20) / 20
            else:
                # For other instruments, use default 20% SL
                sl_price = entry_price * 1.20
            return sl_price
        except Exception as e:
            logger.log("ERROR", f"Error calculating SL for {symbol}: {e}")
            return None
                                     
                                     
    def _update_sl_series(self, symbol, sl_price, is_trail_update=False):
        """Update SL series with horizontal line at SL price - supports trail updates"""
        if symbol not in self.series['sl']:
            logger.log("WARNING", f"No SL series found for {symbol}")
            return

        # Check current SL
        current_sl_price = None
        if self.series['sl'][symbol].count() > 0:
            current_sl_price = self.series['sl'][symbol].at(0).y()

        # Skip redundant updates
        if (current_sl_price is not None and 
            abs(current_sl_price - sl_price) < 0.01 and 
            not is_trail_update):
            return  

        # Clear existing points
        self.series['sl'][symbol].clear()

        # Get time range for this symbol
        symbol_data = self.plot_data[self.plot_data['Symbol'] == symbol]
        if not symbol_data.empty:
            min_time = symbol_data['DateTime'].min() - timedelta(minutes=5)
            max_time = symbol_data['DateTime'].max() + timedelta(minutes=5)
        else:
            # Fallback if no data
            min_time = datetime.now(self.ist) - timedelta(minutes=30)
            max_time = datetime.now(self.ist) + timedelta(minutes=30)

        # Convert to QDateTime
        min_qdt = self._convert_to_ist_qdatetime(min_time)
        max_qdt = self._convert_to_ist_qdatetime(max_time)

        # Add SL horizontal line
        self.series['sl'][symbol].append(min_qdt.toMSecsSinceEpoch(), sl_price)
        self.series['sl'][symbol].append(max_qdt.toMSecsSinceEpoch(), sl_price)

        # Build label text
        symbol_color = self._get_symbol_color(symbol)
        label_text = f"{symbol} - SL"
        if is_trail_update and current_sl_price is not None:
            change = sl_price - current_sl_price
            change_symbol = "↑" if change > 0 else "↓"
            label_text += f" {change_symbol}{abs(change):.2f}"
        label_text += f" - {sl_price:.2f}"

        # Create label if needed
        if symbol not in self.price_labels['sl']:
            label = QGraphicsSimpleTextItem()
            label.setFont(QFont("Arial", 8, QFont.Bold))  # ✅ Bold for SL labels
            label.setBrush(QBrush(symbol_color))
            self.chart.scene().addItem(label)
            self.price_labels['sl'][symbol] = label

        # Always update label text & position using helper
        last_point = self.series['sl'][symbol].at(self.series['sl'][symbol].count() - 1)
        self._place_label(
            self.price_labels['sl'][symbol],
            label_text,
            symbol_color,
            QPointF(last_point.x(), last_point.y()),
            x_offset=5,
            y_offset=15
        )

        # Log change
        if current_sl_price is not None:
            change_msg = f"(change: {sl_price - current_sl_price:.2f})" if is_trail_update else ""
            logger.log("INFO", f"Updated SL series for {symbol} at price {sl_price:.2f} {change_msg}")
                           


    def _round_to_nice_interval(self, value, direction="nearest"):
        """Round a value to a nice interval for Y-axis ticks"""
        if value == 0:
            return 0
            
        # Determine the order of magnitude
        magnitude = 10 ** math.floor(math.log10(abs(value)))
        
        # Normalize the value
        normalized = abs(value) / magnitude
        
        # Define nice intervals
        nice_intervals = [1, 2, 5, 10]
        
        # Find the appropriate interval
        for interval in nice_intervals:
            if normalized <= interval:
                if direction == "floor":
                    result = math.floor(value / (interval * magnitude / 10)) * (interval * magnitude / 10)
                elif direction == "ceil":
                    result = math.ceil(value / (interval * magnitude / 10)) * (interval * magnitude / 10)
                else:  # nearest
                    result = round(value / (interval * magnitude / 10)) * (interval * magnitude / 10)
                return result
        
        # Fallback
        if direction == "floor":
            return math.floor(value)
        elif direction == "ceil":
            return math.ceil(value)
        else:
            return round(value)            
        

    def _get_current_sl_from_state(self, symbol):
        """Get current SL price from strategy state file for comparison"""
        try:
            # Get the logs directory path
            main_app_dir = os.path.dirname(os.path.abspath(__file__))
            logs_dir = os.path.join(main_app_dir, "logs")
            
            # Create filename with current date
            date_str = datetime.now(self.ist).strftime('%Y-%m-%d')
            state_file = os.path.join(logs_dir, f"{date_str}_ibbm_strategy_state.csv")
            
            if os.path.exists(state_file):
                df = pd.read_csv(state_file)
                if not df.empty:
                    last_state = df.iloc[-1]
                    # Check both CE and PE positions
                    for leg in ['ce', 'pe']:
                        symbol_col = f"{leg}_symbol"
                        sl_col = f"{leg}_sl_price"
                        
                        if (symbol_col in last_state and 
                            pd.notna(last_state[symbol_col]) and
                            last_state[symbol_col] == symbol and
                            sl_col in last_state and
                            pd.notna(last_state[sl_col])):
                            return float(last_state[sl_col])
        except Exception as e:
            logger.log("ERROR", f"Error reading SL from state file: {e}")
        return None        
        
        
    def _place_label(self, label_item, text, symbol_color, chart_point, x_offset=5, y_offset=0):
        """
        Place/update a label on the chart after axes are updated.
        """
        def do_place():
            pos = self.chart.mapToPosition(chart_point)
            label_item.setText(text)
            label_item.setBrush(QBrush(symbol_color))
            label_item.setPos(pos.x() + x_offset, pos.y() + y_offset)

        # Delay until chart has updated its axes & layout
        QTimer.singleShot(0, do_place)
        