# SecureWatch — WinRM Connection Tracker & Log Monitor

A real-time remote access connection monitor and security log auditing tool for Windows. SecureWatch parses Windows Security Logs (Event ID 4624) and WinRM Operational Logs to audit RDP and WinRM connection attempts, helping administrators monitor remote connections with a zero-agent footprint.

## Features
- **Real-Time Live Auditing:** Track active connection requests and authentication results as they occur.
- **Forensic Logs Inspection:** Access session parameters, timelines, and raw XML logs for RDP/WinRM access.
- **Interactive UI Dashboard:** Filter events dynamically by User, Source IP, Protocol, Status, and Log Source.
- **Reporting & Exports:** Generate and download connection reports directly as CSV or Excel spreadsheets.
- **Admin Privilege Handshake:** Detects admin privileges on launch, requesting UAC elevation automatically to unlock access to system-restricted Security channels.

## Technologies Used
- **Backend:** Python, FastAPI, Uvicorn
- **Data Analysis:** Pandas (for exporting and querying)
- **Windows APIs:** PyWin32 (to interface with native event log channels)
- **Frontend:** Glassmorphism HTML5, Vanilla CSS, JS

## Installation & Setup

1. **Clone the repository:**
   ```bash
   git clone https://github.com/kundanchauhan/winrmlogger.git
   cd winrmlogger
   ```

2. **Install requirements:**
   ```bash
   pip install -r requirements.txt
   ```

3. **Run the tracker application:**
   ```bash
   python app.py
   ```
   *(SecureWatch requires administrator privileges to inspect the `Security` event logs. An elevated prompt will automatically launch if run as standard user.)*

4. **Access the dashboard:**
   Open [http://localhost:8000](http://localhost:8000) in your web browser.

## Project Structure
```
winrmlogger/
│
├── app.py              # FastAPI server & UAC elevation orchestration
├── event_tracker.py    # Windows Event Log query engine (using win32evtlog)
├── requirements.txt    # Python dependencies
│
├── static/             # Frontend Dashboard Application
│   ├── index.html      # UI Dashboard Layout
│   ├── index.css       # Glassmorphism dark mode system
│   └── app.js          # API data binding & filtering logic
│
└── screenshots/        # Redacted UI screenshots
    ├── logWatcher1.PNG
    ├── logWatcher2.PNG
    ├── logWatcher3.PNG
    └── logWatcher4.PNG
```

## License
MIT License. Created by [Kundan Chauhan](https://kundanchauhan.github.io/).
