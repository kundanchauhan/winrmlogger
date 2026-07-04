import sys
import os
import time
import webbrowser
import logging
import tempfile
from threading import Timer
import io
import datetime
from fastapi import FastAPI, BackgroundTasks, Query
from fastapi.staticfiles import StaticFiles
from fastapi.responses import StreamingResponse, RedirectResponse
import uvicorn
import pandas as pd

# Import the event tracker module
from event_tracker import (
    is_admin, 
    get_winrm_service_status, 
    get_all_winrm_events,
    get_all_remote_access_events
)

# Setup logging
logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)

app = FastAPI(
    title="WinRM Connection Tracker API",
    description="Backend API for querying, filtering, and exporting WinRM access attempts.",
    version="1.0.0"
)

# Relaunch helper for admin elevation
def trigger_uac_elevation() -> bool:
    """
    Use a temporary VBScript launcher to request admin elevation.
    The VBS runs ShellExecute with runas so the UAC prompt actually appears.
    We delay the new process start by 2 seconds to allow the current server
    to shut down cleanly and free port 8000 before the elevated copy binds to it.
    """
    try:
        import ctypes
        
        # Build the command string for running this script as admin
        script_path = os.path.abspath(sys.argv[0])
        python_exe  = sys.executable
        
        # Extra args beyond the script path (if any)
        extra_args = sys.argv[1:]
        extra_str  = " ".join(f'"{a}"' if " " in a else a for a in extra_args)
        cmd_args   = f'"{script_path}" {extra_str}'.strip()
        
        # Write a temporary VBScript that:
        #   1. Waits 2 seconds for current process to exit
        #   2. Launches Python with runas to get the UAC prompt
        vbs_content = f'''
WScript.Sleep 2000
Set oShell = CreateObject("Shell.Application")
oShell.ShellExecute "{python_exe}", "{cmd_args}", "", "runas", 1
'''
        vbs_fd, vbs_path = tempfile.mkstemp(suffix=".vbs", prefix="winrm_uac_")
        with os.fdopen(vbs_fd, 'w') as f:
            f.write(vbs_content)
        
        logger.info(f"Triggering UAC via VBS launcher: {vbs_path}")
        
        # Run the VBScript (it runs asynchronously and will do the runas itself)
        result = ctypes.windll.shell32.ShellExecuteW(
            None,
            "open",
            "wscript.exe",
            f'"{vbs_path}"',
            None,
            0   # SW_HIDE – no extra window
        )
        return int(result) > 32
    except Exception as e:
        logger.error(f"UAC elevation prompt trigger failed: {e}")
        return False

def terminate_current_process():
    """Wait briefly then exit the application."""
    time.sleep(1.0)
    logger.info("Exiting non-admin instance following UAC elevation.")
    os._exit(0)

@app.get("/api/status")
def get_status():
    """Retrieve runtime metadata and WinRM system configurations."""
    elevated = is_admin()
    winrm_status = get_winrm_service_status()
    mode = "Security + Operational Channels (Admin Mode)" if elevated else "WinRM Operational Fallback (Limited Mode)"
    
    return {
        "is_admin": elevated,
        "winrm_service_status": winrm_status,
        "scanning_mode": mode,
        "server_time": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "os_platform": sys.platform
    }

# ─── Live Connection Monitor State ────────────────────────────────────────────
# We keep a server-side set of "seen" event fingerprints so we can tell the
# frontend about NEW connections since the last poll – without resending history.
_seen_event_keys: set[str] = set()
_monitor_initialized: bool = False

def _event_key(e: dict) -> str:
    """Stable fingerprint for deduplication: timestamp + user + ip + event_id."""
    return f"{e['timestamp_raw']}|{e['username']}|{e['ip_address']}|{e['event_id']}"

@app.get("/api/live-check")
def live_check():
    """
    Poll for new remote access events that arrived since the last call.
    On the very first call we load all recent events to build a baseline
    (so the user is NOT spammed with the entire history), then on subsequent
    calls we return only truly new entries.
    Returns: list of new event dicts (empty list = nothing new).
    """
    global _seen_event_keys, _monitor_initialized

    # Fetch the last 1 day worth of events (light query, runs fast)
    events, _, _ = get_all_remote_access_events(days=1)

    if not _monitor_initialized:
        # Baseline: remember everything already present – don't alert on it
        for e in events:
            _seen_event_keys.add(_event_key(e))
        _monitor_initialized = True
        logger.info(f"Live monitor initialized with {len(_seen_event_keys)} baseline events.")
        return {"new_events": [], "total_seen": len(_seen_event_keys)}

    # Find events we haven't seen before
    new_events = []
    for e in events:
        key = _event_key(e)
        if key not in _seen_event_keys:
            _seen_event_keys.add(key)
            new_events.append(e)

    if new_events:
        logger.info(f"Live monitor detected {len(new_events)} new remote access event(s).")

    return {
        "new_events": new_events,
        "total_seen": len(_seen_event_keys)
    }


@app.get("/api/events")
def get_events(
    days: int = Query(30, description="Filter logs from last N days", ge=1, le=180),
    search: str = Query("", description="Search term for username or IP address"),
    status: str = Query("", description="Filter by status (Success or Failure)"),
    time_range: str = Query("", description="Filter by time of day: morning|afternoon|evening|night"),
    access_type: str = Query("", description="Filter by access type: winrm|rdp|all")
):
    """Retrieve and filter WinRM and RDP remote access event logs."""
    # Fetch events using the unified remote access orchestrator
    events, method, elevated = get_all_remote_access_events(days)
    
    # Apply filtering
    filtered_events = events
    
    if search:
        search_lower = search.lower()
        filtered_events = [
            e for e in filtered_events 
            if search_lower in e['username'].lower() or search_lower in e['ip_address'].lower()
        ]
        
    if status:
        status_lower = status.lower()
        filtered_events = [
            e for e in filtered_events 
            if e['status'].lower() == status_lower
        ]
    
    # Filter by time of day
    if time_range:
        def in_time_range(ts_str: str) -> bool:
            try:
                dt = datetime.datetime.strptime(ts_str, "%Y-%m-%d %H:%M:%S")
                hour = dt.hour
                if time_range == "morning":   return 6  <= hour < 12
                if time_range == "afternoon": return 12 <= hour < 17
                if time_range == "evening":   return 17 <= hour < 21
                if time_range == "night":     return hour >= 21 or hour < 6
                return True
            except Exception:
                return True
        filtered_events = [e for e in filtered_events if in_time_range(e['timestamp'])]

    # Filter by access type (winrm vs rdp/mstsc)
    if access_type and access_type.lower() != "all":
        if access_type.lower() == "winrm":
            filtered_events = [e for e in filtered_events if e.get('access_type', 'winrm') == 'winrm']
        elif access_type.lower() == "rdp":
            filtered_events = [e for e in filtered_events if e.get('access_type', '') == 'rdp']
        
    # Calculate statistics from ALL events (before initiation filter, for accurate totals)
    total_attempts = len(filtered_events)
    successful_count = sum(1 for e in filtered_events if e['status'] == 'Success')
    failed_count = sum(1 for e in filtered_events if e['status'] == 'Failure')
    winrm_count = sum(1 for e in filtered_events if e.get('access_type', 'winrm') == 'winrm')
    rdp_count   = sum(1 for e in filtered_events if e.get('access_type', '') == 'rdp')

    # Return all filtered events so they match the total counts and the user can see all activities.
    return {
        "meta": {
            "days_analyzed": days,
            "method_used": method,
            "is_admin": elevated,
            "total_attempts": total_attempts,
            "successful_connections": successful_count,
            "failed_connections": failed_count,
            "winrm_connections": winrm_count,
            "rdp_connections": rdp_count
        },
        "records": filtered_events
    }

@app.get("/api/sessions")
def get_sessions(
    days: int = Query(30, description="Days to look back", ge=1, le=180)
):
    """
    Return consolidated RDP session timelines grouped by IP address.
    Each session shows: connect time, disconnect/logoff time, duration, username, IP.
    Sessions without an end event are marked as 'Active'.
    """
    def _compute_duration(start_str: str, end_str: str) -> str:
        """Return human-readable duration between two 'YYYY-MM-DD HH:MM:SS' strings."""
        try:
            fmt = "%Y-%m-%d %H:%M:%S"
            delta = datetime.datetime.strptime(end_str, fmt) - datetime.datetime.strptime(start_str, fmt)
            total = int(delta.total_seconds())
            if total < 0:
                return "< 0s"
            h, rem = divmod(total, 3600)
            m, s   = divmod(rem, 60)
            if h:   return f"{h}h {m}m {s}s"
            if m:   return f"{m}m {s}s"
            return f"{s}s"
        except Exception:
            return "Unknown"

    events, _, _ = get_all_remote_access_events(days)

    # Keep only RDP events from TermSvcs that have an rdp_action
    rdp_evs = [
        e for e in events
        if e.get('access_type') == 'rdp' and e.get('rdp_action')
    ]

    # Sort chronologically (oldest first) so we can pair start→end in order
    rdp_evs.sort(key=lambda x: x['timestamp_raw'])

    # Group by (ip_address, session_id) – same IP can have multiple distinct sessions
    from collections import defaultdict
    buckets: dict[tuple, list] = defaultdict(list)
    for e in rdp_evs:
        key = (e['ip_address'], e.get('session_id', 'N/A'))
        buckets[key].append(e)

    sessions = []
    START_ACTIONS = {'logon', 'reconnect'}
    END_ACTIONS   = {'logoff', 'disconnect'}

    for (ip, sid), evs in buckets.items():
        # Walk events in time order and pair each start with the next end
        pending_start = None
        for ev in evs:
            action = ev.get('rdp_action', '')
            if action in START_ACTIONS:
                pending_start = ev   # overwrite if there were two starts with no end
            elif action in END_ACTIONS and pending_start:
                # Completed session
                sessions.append({
                    "ip_address":    ip,
                    "username":      pending_start['username'],
                    "session_id":    sid,
                    "connect_time":  pending_start['timestamp'],
                    "connect_event": pending_start['event_id'],
                    "connect_action": pending_start['rdp_action'],
                    "disconnect_time":   ev['timestamp'],
                    "disconnect_event":  ev['event_id'],
                    "disconnect_action": ev['rdp_action'],
                    "duration":      _compute_duration(pending_start['timestamp'], ev['timestamp']),
                    "status":        "Disconnected" if ev['rdp_action'] == 'disconnect' else "Logged Off",
                    "is_active":     False,
                })
                pending_start = None
            elif action in END_ACTIONS and not pending_start:
                # Orphan end event (start was before our look-back window)
                sessions.append({
                    "ip_address":    ip,
                    "username":      ev['username'],
                    "session_id":    sid,
                    "connect_time":  None,
                    "connect_event": None,
                    "connect_action": None,
                    "disconnect_time":   ev['timestamp'],
                    "disconnect_event":  ev['event_id'],
                    "disconnect_action": ev['rdp_action'],
                    "duration":      "Unknown (started before log window)",
                    "status":        "Disconnected" if ev['rdp_action'] == 'disconnect' else "Logged Off",
                    "is_active":     False,
                })

        # If there's an unpaired start – session is still active
        if pending_start:
            sessions.append({
                "ip_address":    ip,
                "username":      pending_start['username'],
                "session_id":    sid,
                "connect_time":  pending_start['timestamp'],
                "connect_event": pending_start['event_id'],
                "connect_action": pending_start['rdp_action'],
                "disconnect_time":   None,
                "disconnect_event":  None,
                "disconnect_action": None,
                "duration":      None,
                "status":        "Active",
                "is_active":     True,
            })

    # Sort: active sessions first, then most recently connected
    sessions.sort(key=lambda s: (not s['is_active'], s['connect_time'] or ''), reverse=True)

    return {
        "days_analyzed": days,
        "total_sessions": len(sessions),
        "sessions": sessions
    }


@app.get("/api/session-events")
def get_session_events(
    session_id: str = Query(..., description="TermSvcs Session ID to look up"),
    timestamp_raw: str = Query("", description="Raw timestamp of the clicked event to isolate the session block"),
    event_id: str = Query("", description="Event ID of the clicked event to isolate the session block"),
    days: int = Query(30, description="Days to look back", ge=1, le=180)
):
    """
    Return all raw events that belong to a specific TermSvcs session, plus a
    computed summary (login time, logout time, duration, active status).
    Used by the Inspect modal to display the full session picture.
    """
    def _fmt_duration(start_str: str, end_str: str) -> str:
        try:
            fmt = "%Y-%m-%d %H:%M:%S"
            delta = datetime.datetime.strptime(end_str, fmt) - datetime.datetime.strptime(start_str, fmt)
            total = int(delta.total_seconds())
            if total < 0:
                return "< 0s"
            h, rem = divmod(total, 3600)
            m, s   = divmod(rem, 60)
            return f"{h:02d}:{m:02d}:{s:02d}"
        except Exception:
            return "Unknown"

    # Use a larger lookback window (180 days) specifically for tracing the login of this session,
    # so we don't end up with "Unknown" login times for sessions initiated before the filter range.
    all_events, _, _ = get_all_remote_access_events(days=180)

    # Collect all TermSvcs events sharing this session_id
    session_evs = [
        e for e in all_events
        if e.get('session_id') == session_id
    ]

    # Sort chronologically (oldest first)
    session_evs.sort(key=lambda x: x['timestamp_raw'])

    # Find the target event in the chronological sequence to isolate the specific session block
    target_idx = -1
    if timestamp_raw:
        for i, ev in enumerate(session_evs):
            if ev.get('timestamp_raw') == timestamp_raw and (not event_id or str(ev.get('event_id')) == str(event_id)):
                target_idx = i
                break
        
        if target_idx == -1:
            for i, ev in enumerate(session_evs):
                if ev.get('timestamp_raw') == timestamp_raw:
                    target_idx = i
                    break

    if target_idx != -1:
        # Find the login (start) event by walking backwards from target_idx
        login_event = None
        for i in range(target_idx, -1, -1):
            ev = session_evs[i]
            if ev.get('rdp_action') in ('logon', 'reconnect'):
                login_event = ev
                break
            # If we hit an end event from a previous session, we stop walking back
            if i < target_idx and ev.get('rdp_action') in ('logoff', 'disconnect'):
                break
        
        # Find the logout (end) event by walking forwards from target_idx
        logout_event = None
        for i in range(target_idx, len(session_evs)):
            ev = session_evs[i]
            if ev.get('rdp_action') in ('logoff', 'disconnect'):
                logout_event = ev
                break
            # If we hit a start event from a subsequent session, we stop walking forward
            if i > target_idx and ev.get('rdp_action') in ('logon', 'reconnect'):
                break

        is_active = (logout_event is None)
    else:
        # Fallback to general pairing if target event info is missing or not found
        # The login event is the earliest logon or reconnect event
        login_event = next((e for e in session_evs if e.get('rdp_action') in ('logon', 'reconnect')), None)
        
        # Check if the session is currently active (the latest event in the timeline is a start event)
        is_active = False
        if session_evs:
            is_active = session_evs[-1].get('rdp_action') in ('logon', 'reconnect')
        
        if is_active:
            logout_event = None
        else:
            # Find the latest disconnect or logoff event
            logout_event = next((e for e in reversed(session_evs) if e.get('rdp_action') in ('logoff', 'disconnect')), None)

    login_time   = login_event['timestamp']  if login_event  else None
    logout_time  = logout_event['timestamp'] if logout_event else None
    username     = (login_event or (session_evs[0] if session_evs else {})).get('username', 'Unknown')
    ip_address   = (login_event or (session_evs[0] if session_evs else {})).get('ip_address', 'Unknown')

    if login_time and logout_time:
        duration = _fmt_duration(login_time, logout_time)
    else:
        duration = None

    summary = {
        "username":    username,
        "ip_address":  ip_address,
        "login_time":  login_time,
        "logout_time": logout_time,
        "duration":    duration,
        "is_active":   is_active,
    }

    return {
        "session_id": session_id,
        "summary":    summary,
        "events":     session_evs,
    }

@app.get("/api/export")
def export_csv(
    days: int = Query(30, description="Filter logs from last N days", ge=1, le=180),
    search: str = Query("", description="Search term for username or IP address"),
    status: str = Query("", description="Filter by status (Success or Failure)"),
    time_range: str = Query("", description="Filter by time of day: morning|afternoon|evening|night"),
    access_type: str = Query("", description="Filter by access type: winrm|rdp|all")
):
    """Generate and stream a CSV file containing the filtered log attempts."""
    # Re-fetch and apply identical filters
    events, _, _ = get_all_remote_access_events(days)
    
    filtered_events = events
    if search:
        search_lower = search.lower()
        filtered_events = [
            e for e in filtered_events 
            if search_lower in e['username'].lower() or search_lower in e['ip_address'].lower()
        ]
        
    if status:
        status_lower = status.lower()
        filtered_events = [
            e for e in filtered_events 
            if e['status'].lower() == status_lower
        ]
    
    if time_range:
        def in_time_range(ts_str: str) -> bool:
            try:
                dt = datetime.datetime.strptime(ts_str, "%Y-%m-%d %H:%M:%S")
                hour = dt.hour
                if time_range == "morning":   return 6  <= hour < 12
                if time_range == "afternoon": return 12 <= hour < 17
                if time_range == "evening":   return 17 <= hour < 21
                if time_range == "night":     return hour >= 21 or hour < 6
                return True
            except Exception:
                return True
        filtered_events = [e for e in filtered_events if in_time_range(e['timestamp'])]

    if access_type and access_type.lower() != "all":
        if access_type.lower() == "winrm":
            filtered_events = [e for e in filtered_events if e.get('access_type', 'winrm') == 'winrm']
        elif access_type.lower() == "rdp":
            filtered_events = [e for e in filtered_events if e.get('access_type', '') == 'rdp']

    # Generate CSV dataset in memory
    csv_buffer = io.StringIO()
    
    csv_data = []
    for record in filtered_events:
        csv_data.append({
            'Timestamp': record['timestamp'],
            'Username': record['username'],
            'Source IP Address': record['ip_address'],
            'Authentication Type': record['auth_type'],
            'Access Type': record.get('access_type', 'winrm').upper(),
            'Status': record['status'],
            'Event ID': record['event_id'],
            'Log Source': record['log_channel'],
            'Details': record['details']
        })
        
    df = pd.DataFrame(csv_data)
    df.to_csv(csv_buffer, index=False, encoding='utf-8')
    csv_buffer.seek(0)
    
    filename = f"remote_access_log_{datetime.date.today()}.csv"
    headers = {
        'Content-Disposition': f'attachment; filename="{filename}"'
    }
    
    return StreamingResponse(
        io.BytesIO(csv_buffer.getvalue().encode('utf-8')), 
        media_type="text/csv", 
        headers=headers
    )

@app.post("/api/relaunch")
def relaunch_app(background_tasks: BackgroundTasks):
    """Request UAC elevation to relaunch the server process as Administrator."""
    if is_admin():
        return {"status": "ignored", "message": "Application is already running with administrative rights."}
        
    success = trigger_uac_elevation()
    if success:
        # Schedule process termination in the background after sending this response
        background_tasks.add_task(terminate_current_process)
        return {
            "status": "success", 
            "message": "UAC elevation requested. Please check your taskbar for the prompt."
        }
    else:
        return {
            "status": "error", 
            "message": "Failed to trigger UAC elevation prompt. Run the command prompt as administrator."
        }

# Mount static files directory
# We ensure the static directory exists before mounting to prevent startup failures
os.makedirs("static", exist_ok=True)
app.mount("/", StaticFiles(directory="static", html=True), name="static")

def open_browser():
    """Auto-launch client browser once server is running."""
    try:
        logger.info("Auto-opening connection tracker browser UI...")
        webbrowser.open_new("http://127.0.0.1:8000")
    except Exception as e:
        logger.error(f"Failed to auto-open browser: {e}")

if __name__ == "__main__":
    # Start browser auto-opener thread
    Timer(1.5, open_browser).start()
    
    # Run the Uvicorn web server
    logger.info("Starting WinRM Connection Tracker server on http://127.0.0.1:8000")
    uvicorn.run(app, host="127.0.0.1", port=8000, log_level="info")
