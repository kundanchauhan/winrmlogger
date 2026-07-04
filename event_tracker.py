import ctypes
import re
import datetime
import xml.etree.ElementTree as ET
import logging
import subprocess
import win32evtlog
import win32security
import pandas as pd

# Setup logging
logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)

# Common Windows Logon Error Codes (SubStatus) mapped to human-readable messages
STATUS_MAP = {
    '0xc000006a': 'Invalid password (misspelled or incorrect)',
    '0xc0000064': 'Username does not exist',
    '0xc000006d': 'Bad credentials (username or password)',
    '0xc000006e': 'Logon blocked by account restriction',
    '0xc000006f': 'Logon outside allowed hours',
    '0xc0000070': 'Workstation restriction prevents logon',
    '0xc0000071': 'Password expired',
    '0xc0000072': 'Account disabled',
    '0xc0000193': 'Account expired',
    '0xc000005e': 'No logon servers available to service the request',
    '0xc000015b': 'Logon type not granted (e.g. needs Remote Interactive privilege)',
    '0xc0000224': 'Password change required before logon',
    '0xc0000234': 'Account locked out',
}

# IPs that indicate a local console (non-remote) session – always ignored
_LOCAL_CONSOLE_IPS = {'127.0.0.1', '::1', 'localhost', '-', 'local'}

def is_local_console_ip(ip: str) -> bool:
    """Return True if the IP represents a local/loopback session that should be ignored."""
    if not ip:
        return True
    ip_lower = ip.strip().lower()
    # Exact match against known local identifiers
    if ip_lower in _LOCAL_CONSOLE_IPS:
        return True
    # Starts-with match catches '127.0.0.1 (Local Console)' variants
    if ip_lower.startswith('127.0.0.1'):
        return True
    return False

def is_admin() -> bool:
    """Check if the current process is running with Administrator privileges."""
    try:
        return ctypes.windll.shell32.IsUserAnAdmin() != 0
    except Exception as e:
        logger.error(f"Error checking admin privileges: {e}")
        return False

def get_winrm_service_status() -> str:
    """Check the status of the WinRM service on this machine."""
    try:
        out = subprocess.check_output(
            ["sc", "query", "WinRM"], 
            stderr=subprocess.DEVNULL, 
            creationflags=subprocess.CREATE_NO_WINDOW
        )
        out_str = out.decode("utf-8", errors="ignore")
        if "RUNNING" in out_str:
            return "Running"
        elif "STOPPED" in out_str:
            return "Stopped"
        elif "START_PENDING" in out_str:
            return "Starting"
        elif "STOP_PENDING" in out_str:
            return "Stopping"
        else:
            return "Unknown"
    except subprocess.CalledProcessError:
        return "Not Installed"
    except Exception as e:
        logger.error(f"Error checking WinRM service status: {e}")
        return "Unknown"

def resolve_sid(sid_str: str) -> str:
    """Resolve a Security Identifier (SID) string to a DOMAIN\\Username format."""
    if not sid_str:
        return "Unknown"
    # Ignore standard system/built-in SIDs to keep it clean
    if sid_str in ["S-1-5-18", "S-1-5-19", "S-1-5-20"]:
        return "SYSTEM" if sid_str == "S-1-5-18" else "LOCAL SERVICE" if sid_str == "S-1-5-19" else "NETWORK SERVICE"
    try:
        sid = win32security.ConvertStringSidToSid(sid_str)
        name, domain, account_type = win32security.LookupAccountSid(None, sid)
        if domain:
            return f"{domain}\\{name}"
        return name
    except Exception:
        return sid_str

def parse_system_time(sys_time_str: str) -> tuple[datetime.datetime, str]:
    """Parse a SystemTime string from the Event XML and return a datetime object and local display string."""
    try:
        # Expected format: "2026-06-03T18:41:16.0009454Z" or similar
        # Strip trailing Z and fractional seconds beyond microsecond resolution
        time_part = sys_time_str
        if time_part.endswith('Z'):
            time_part = time_part[:-1]
        
        # Handle fractional seconds
        if '.' in time_part:
            base, frac = time_part.split('.')
            frac = frac[:6]  # Limit to 6 digits (microseconds)
            time_part = f"{base}.{frac}"
            dt_utc = datetime.datetime.strptime(time_part, "%Y-%m-%dT%H:%M:%S.%f")
        else:
            dt_utc = datetime.datetime.strptime(time_part, "%Y-%m-%dT%H:%M:%S")
            
        dt_utc = dt_utc.replace(tzinfo=datetime.timezone.utc)
        
        # Convert to local timezone
        dt_local = dt_utc.astimezone()
        display_str = dt_local.strftime("%Y-%m-%d %H:%M:%S")
        return dt_local, display_str
    except Exception as e:
        logger.warning(f"Error parsing system time '{sys_time_str}': {e}")
        # Return fallback current time
        now = datetime.datetime.now()
        return now, now.strftime("%Y-%m-%d %H:%M:%S")

def extract_xml_data(xml_str: str) -> dict:
    """Parse raw XML from Event Log and extract event metadata and EventData."""
    try:
        root = ET.fromstring(xml_str)
        
        # Extract System details (using namespace-agnostic search)
        system_node = root.find('.//{*}System')
        event_id = None
        time_created_str = None
        computer = "Unknown"
        user_sid = None
        
        if system_node is not None:
            id_node = system_node.find('{*}EventID')
            if id_node is not None:
                event_id = int(id_node.text)
                
            time_node = system_node.find('{*}TimeCreated')
            if time_node is not None:
                time_created_str = time_node.get('SystemTime')
                
            comp_node = system_node.find('{*}Computer')
            if comp_node is not None:
                computer = comp_node.text
                
            sec_node = system_node.find('{*}Security')
            if sec_node is not None:
                user_sid = sec_node.get('UserID')

        # Extract EventData details
        event_data = {}
        data_nodes = root.findall('.//{*}EventData/{*}Data')
        for node in data_nodes:
            name = node.get('Name')
            if name:
                event_data[name] = node.text

        return {
            'event_id': event_id,
            'time_created_str': time_created_str,
            'computer': computer,
            'user_sid': user_sid,
            'event_data': event_data,
            'raw_xml': xml_str
        }
    except Exception as e:
        logger.error(f"Error parsing XML structure: {e}")
        return {}

def get_winrm_events_from_security(days: int = 30) -> list[dict]:
    """
    Query Security Log for WinRM authentications (Event IDs 4624, 4625).
    Requires administrator privileges.
    """
    events_list = []
    
    # Calculate start date for query
    start_date = datetime.datetime.utcnow() - datetime.timedelta(days=days)
    start_time_str = start_date.strftime("%Y-%m-%dT%H:%M:%S.000Z")
    
    # XPath Query: Get successful and failed logons (Logon Type 3) within time range
    # Note: We filter for LogonType=3 network logons, and then check LogonProcessName = wsmsvc
    xpath_query = (
        f"*[System[(EventID=4624 or EventID=4625) and "
        f"TimeCreated[@SystemTime >= '{start_time_str}']]]"
    )
    
    logger.info(f"Querying Security log for events in last {days} days (XPath: {xpath_query})")
    
    try:
        q = win32evtlog.EvtQuery(
            'Security', 
            win32evtlog.EvtQueryReverseDirection, 
            xpath_query, 
            None
        )
    except Exception as e:
        # Rethrow so the caller knows the query failed (e.g. Access Denied)
        raise e

    # Fetch events in chunks
    while True:
        events = win32evtlog.EvtNext(q, 100, -1, 0)
        if not events:
            break
            
        for event in events:
            try:
                xml_str = win32evtlog.EvtRender(event, win32evtlog.EvtRenderEventXml)
                parsed = extract_xml_data(xml_str)
                if not parsed:
                    continue
                
                event_data = parsed['event_data']
                logon_process = event_data.get('LogonProcessName', '').strip().lower()
                logon_type = event_data.get('LogonType', '').strip()
                
                # Filter for WinRM Logon attempts (typically LogonProcessName is 'wsmsvc')
                # Sometimes it might be represented as 'wsman' or 'winrm'
                is_winrm = any(term in logon_process for term in ['wsmsvc', 'wsman', 'winrm'])
                
                if not is_winrm:
                    continue
                
                # Check logon type. WinRM remote executions are network logons (Type 3)
                if logon_type != '3':
                    continue

                event_id = parsed['event_id']
                _, display_time = parse_system_time(parsed['time_created_str'])
                
                # Extract User
                user_name = event_data.get('TargetUserName', 'Unknown')
                domain = event_data.get('TargetDomainName', '')
                full_user = f"{domain}\\{user_name}" if domain and domain not in ["-", "NT AUTHORITY"] else user_name
                
                # Extract IP Address
                ip_addr = event_data.get('IpAddress', 'Unknown')

                # Skip local loopback WinRM sessions
                if is_local_console_ip(ip_addr):
                    continue

                # Extract Auth Type
                auth_type = event_data.get('AuthenticationPackageName', 'Unknown')
                
                # Determine status and details
                status = "Success" if event_id == 4624 else "Failure"
                logon_id = event_data.get('TargetLogonId', None)
                
                details = f"Logon Process: {event_data.get('LogonProcessName', '')}"
                if event_id == 4625:
                    sub_status = event_data.get('SubStatus', '').strip().lower()
                    reason = STATUS_MAP.get(sub_status, f"Error Code: {sub_status}")
                    details += f" | Failure Reason: {reason}"
                
                events_list.append({
                    'timestamp': display_time,
                    'timestamp_raw': parsed['time_created_str'],
                    'username': full_user,
                    'ip_address': ip_addr,
                    'auth_type': auth_type,
                    'status': status,
                    'event_id': event_id,
                    'logon_id': logon_id,
                    'log_channel': 'Security',
                    'is_initiation_event': True,
                    'details': details,
                    'raw_xml': xml_str
                })
            except Exception as ex:
                logger.warning(f"Error parsing Security event: {ex}")
                
    logger.info(f"Retrieved {len(events_list)} WinRM connection events from Security Log.")
    return events_list

def get_winrm_events_from_operational(days: int = 30) -> list[dict]:
    """
    Query Microsoft-Windows-WinRM/Operational for connection attempts.
    Works without administrator privileges.
    Focuses on:
    - Event ID 91: Successful WSMan shell creation (contains user & source IP).
    - Event ID 142: WSMan operation failure.
    """
    events_list = []
    
    # Calculate start date for query
    start_date = datetime.datetime.utcnow() - datetime.timedelta(days=days)
    start_time_str = start_date.strftime("%Y-%m-%dT%H:%M:%S.000Z")
    
    # Query only Event ID 91 (WSMan Shell Created = successful WinRM session initiation)
    # Event ID 142 (WSMan operation failures) are background errors — excluded intentionally
    xpath_query = (
        f"*[System[EventID=91 and "
        f"TimeCreated[@SystemTime >= '{start_time_str}']]]"
    )
    
    logger.info(f"Querying WinRM Operational log for fallback events in last {days} days (XPath: {xpath_query})")
    
    try:
        q = win32evtlog.EvtQuery(
            'Microsoft-Windows-WinRM/Operational', 
            win32evtlog.EvtQueryReverseDirection, 
            xpath_query, 
            None
        )
    except Exception as e:
        logger.error(f"Error querying WinRM Operational log: {e}")
        return []

    while True:
        events = win32evtlog.EvtNext(q, 100, -1, 0)
        if not events:
            break
            
        for event in events:
            try:
                xml_str = win32evtlog.EvtRender(event, win32evtlog.EvtRenderEventXml)
                parsed = extract_xml_data(xml_str)
                if not parsed:
                    continue
                
                event_id = parsed['event_id']
                _, display_time = parse_system_time(parsed['time_created_str'])
                event_data = parsed['event_data']
                
                if event_id == 91:
                    # Parse username and IP from the resourceUri element
                    # Example format: "http://schemas.microsoft.com/powershell/Microsoft.PowerShell (KUNDAN-PC\kundan clientIP: 172.16.1.173)"
                    resource_uri = event_data.get('resourceUri', '')
                    match = re.search(r'\((?P<user>.+?)\s+clientIP:\s+(?P<ip>[a-fA-F0-9\.\:]+)\)', resource_uri)
                    
                    if match:
                        full_user = match.group('user')
                        ip_addr = match.group('ip')
                    else:
                        full_user = resolve_sid(parsed['user_sid'])
                        ip_addr = "Unknown (Local/Other)"
                    
                    # Skip local loopback WinRM sessions
                    if is_local_console_ip(ip_addr):
                        continue
                        
                    events_list.append({
                        'timestamp': display_time,
                        'timestamp_raw': parsed['time_created_str'],
                        'username': full_user,
                        'ip_address': ip_addr,
                        'auth_type': 'Negotiate/Unknown',
                        'status': 'Success',
                        'event_id': event_id,
                        'log_channel': 'WinRM-Operational',
                        'is_initiation_event': True,
                        'details': f"WSMan Shell Created. Resource URI: {resource_uri}",
                        'raw_xml': xml_str
                    })
                elif event_id == 142:
                    # WSMan operation failure (Enumeration/Invoke errors) — skip, not a user session
                    continue

            except Exception as ex:
                logger.warning(f"Error parsing WinRM Operational event: {ex}")
                
    logger.info(f"Retrieved {len(events_list)} WinRM connection events from WinRM Operational Log.")
    return events_list

def get_all_winrm_events(days: int = 30) -> tuple[list[dict], str, bool]:
    """
    Orchestrate fetching of WinRM events.
    Tries Security log first (requires admin).
    If Access Denied occurs, falls back to WinRM Operational log.
    Returns:
        tuple: (events_list, method_used, is_admin_status)
    """
    is_elevated = is_admin()
    
    if is_elevated:
        try:
            events = get_winrm_events_from_security(days)
            # Stamp access type
            for e in events:
                e.setdefault('access_type', 'winrm')
            # Try to supplement with any operational failures (Event ID 142) if they exist
            op_events = get_winrm_events_from_operational(days)
            for e in op_events:
                e.setdefault('access_type', 'winrm')
            
            # If Security Log has successful WinRM events, use them as source of truth.
            # Otherwise, fall back to successful events from the Operational Log.
            has_sec_success = any(e['status'] == 'Success' for e in events)
            if has_sec_success:
                failures_from_op = [e for e in op_events if e['event_id'] == 142]
                combined = events + failures_from_op
            else:
                combined = events + op_events
            
            # Sort by raw timestamp descending
            combined.sort(key=lambda x: x['timestamp_raw'], reverse=True)
            
            return combined, "Security + Operational Logs (Admin Mode)", True
        except Exception as e:
            logger.warning(f"Failed to query Security Log despite admin check: {e}. Falling back...")
            
    # Fallback mode (user mode or Security log query failed)
    events = get_winrm_events_from_operational(days)
    for e in events:
        e.setdefault('access_type', 'winrm')
    events.sort(key=lambda x: x['timestamp_raw'], reverse=True)
    
    method = "WinRM Operational Log (Limited/User Mode)"
    return events, method, is_elevated


def get_rdp_events_from_security(days: int = 30) -> list[dict]:
    """
    Query the Security log for RDP/MSTSC remote-interactive logons.
    Event IDs 4624 (success) and 4625 (failure) with LogonType=10.
    Requires Administrator privileges.
    """
    events_list = []
    
    start_date = datetime.datetime.utcnow() - datetime.timedelta(days=days)
    start_time_str = start_date.strftime("%Y-%m-%dT%H:%M:%S.000Z")
    
    xpath_query = (
        f"*[System[(EventID=4624 or EventID=4625) and "
        f"TimeCreated[@SystemTime >= '{start_time_str}']]]"
    )
    
    logger.info(f"Querying Security log for RDP events in last {days} days")
    
    try:
        q = win32evtlog.EvtQuery(
            'Security',
            win32evtlog.EvtQueryReverseDirection,
            xpath_query,
            None
        )
    except Exception as e:
        raise e

    while True:
        events = win32evtlog.EvtNext(q, 100, -1, 0)
        if not events:
            break
            
        for event in events:
            try:
                xml_str = win32evtlog.EvtRender(event, win32evtlog.EvtRenderEventXml)
                parsed = extract_xml_data(xml_str)
                if not parsed:
                    continue
                
                event_data = parsed['event_data']
                logon_type = event_data.get('LogonType', '').strip()
                
                # LogonType 10 = RemoteInteractive (RDP/MSTSC)
                if logon_type != '10':
                    continue
                
                event_id = parsed['event_id']
                _, display_time = parse_system_time(parsed['time_created_str'])
                
                user_name = event_data.get('TargetUserName', 'Unknown')
                domain = event_data.get('TargetDomainName', '')
                full_user = f"{domain}\\{user_name}" if domain and domain not in ["-", "NT AUTHORITY"] else user_name
                
                ip_addr = event_data.get('IpAddress', 'Unknown')

                # Skip local console / loopback sessions entirely
                if is_local_console_ip(ip_addr):
                    continue

                auth_type = event_data.get('AuthenticationPackageName', 'Unknown')
                status = "Success" if event_id == 4624 else "Failure"

                # Extract Logon ID for session correlation
                logon_id = event_data.get('TargetLogonId', None)

                details = "RDP/MSTSC Remote Interactive Logon"
                if event_id == 4625:
                    sub_status = event_data.get('SubStatus', '').strip().lower()
                    reason = STATUS_MAP.get(sub_status, f"Error Code: {sub_status}")
                    details += f" | Failure Reason: {reason}"
                
                events_list.append({
                    'timestamp': display_time,
                    'timestamp_raw': parsed['time_created_str'],
                    'username': full_user,
                    'ip_address': ip_addr,
                    'auth_type': auth_type,
                    'status': status,
                    'event_id': event_id,
                    'logon_id': logon_id,
                    'log_channel': 'Security',
                    'access_type': 'rdp',
                    # Security log 4624 LogonType=10 events ARE the login initiation
                    'is_initiation_event': True,
                    'rdp_action': 'logon',
                    'details': details,
                    'raw_xml': xml_str
                })
            except Exception as ex:
                logger.warning(f"Error parsing RDP Security event: {ex}")
    
    logger.info(f"Retrieved {len(events_list)} RDP connection events from Security Log.")
    return events_list


def get_rdp_events_from_termsvcs(days: int = 30) -> list[dict]:
    """
    Query Microsoft-Windows-TerminalServices-LocalSessionManager/Operational for RDP session events.
    Works without full admin (readable by standard users on most configs).
    Event IDs:
      21 - Remote Desktop Services: Session logon succeeded
      23 - Remote Desktop Services: Session logoff succeeded
      25 - Remote Desktop Services: Session reconnect succeeded
      24 - Remote Desktop Services: Session has been disconnected
    """
    events_list = []
    
    start_date = datetime.datetime.utcnow() - datetime.timedelta(days=days)
    start_time_str = start_date.strftime("%Y-%m-%dT%H:%M:%S.000Z")
    
    xpath_query = (
        f"*[System[(EventID=21 or EventID=23 or EventID=24 or EventID=25) and "
        f"TimeCreated[@SystemTime >= '{start_time_str}']]]"
    )
    
    logger.info(f"Querying TerminalServices-LocalSessionManager/Operational for RDP events in last {days} days")
    
    try:
        q = win32evtlog.EvtQuery(
            'Microsoft-Windows-TerminalServices-LocalSessionManager/Operational',
            win32evtlog.EvtQueryReverseDirection,
            xpath_query,
            None
        )
    except Exception as e:
        logger.error(f"Error querying TerminalServices log: {e}")
        return []
    
    while True:
        events = win32evtlog.EvtNext(q, 100, -1, 0)
        if not events:
            break
        
        for event in events:
            try:
                xml_str = win32evtlog.EvtRender(event, win32evtlog.EvtRenderEventXml)
                parsed = extract_xml_data(xml_str)
                if not parsed:
                    continue
                
                event_id = parsed['event_id']
                _, display_time = parse_system_time(parsed['time_created_str'])
                event_data = parsed['event_data']  # Named <Data Name="..."> entries (usually empty here)
                
                # TerminalServices-LocalSessionManager events use <UserData> NOT <EventData>.
                # The actual XML structure is:
                #
                #   <UserData>
                #     <EventXML xmlns='Event_NS'>
                #       <User>KUNDAN-PC\Kundan</User>      ← named tag, NOT <Data Name="">
                #       <SessionID>1</SessionID>
                #       <Address>172.16.1.248</Address>    ← the client IP we need
                #     </EventXML>
                #   </UserData>
                #
                # So we must walk <UserData> children and collect tag → text.
                ud_data: dict[str, str] = {}
                try:
                    root_el = ET.fromstring(xml_str)
                    # All descendants inside UserData
                    for node in root_el.findall('.//{*}UserData//*'):
                        tag = node.tag
                        # Strip namespace prefix if present: {ns}TagName → TagName
                        if '}' in tag:
                            tag = tag.split('}', 1)[1]
                        if node.text and node.text.strip():
                            ud_data[tag] = node.text.strip()
                except Exception as parse_ex:
                    logger.debug(f"UserData parse error for event {event_id}: {parse_ex}")
                
                # Merge: prefer UserData fields, fall back to named EventData
                user_name  = ud_data.get('User')      or event_data.get('User',      'Unknown')
                session_id = ud_data.get('SessionID') or event_data.get('SessionID', 'N/A')
                ip_addr    = ud_data.get('Address')   or event_data.get('Address',   'Unknown')
                
                logger.debug(
                    f"TermSvcs Event {event_id}: user={user_name!r} ip={ip_addr!r} "
                    f"session={session_id!r}  ud_keys={list(ud_data.keys())}"
                )
                
                # Skip local console / loopback sessions entirely
                if is_local_console_ip(ip_addr):
                    logger.debug(f"Skipping local console session: event {event_id}, ip={ip_addr!r}")
                    continue

                if event_id == 21:
                    ev_status  = 'Success'
                    ev_details = f"RDP Session Logon succeeded. Session ID: {session_id}"
                    ev_action  = 'logon'
                    ev_is_init = True
                elif event_id == 25:
                    ev_status  = 'Success'
                    ev_details = f"RDP Session Reconnect succeeded. Session ID: {session_id}"
                    ev_action  = 'reconnect'
                    ev_is_init = False
                elif event_id == 23:
                    ev_status  = 'Success'
                    ev_details = f"RDP Session Logoff. Session ID: {session_id}"
                    ev_action  = 'logoff'
                    ev_is_init = False
                elif event_id == 24:
                    ev_status  = 'Success'
                    ev_details = f"RDP Session Disconnected. Session ID: {session_id}"
                    ev_action  = 'disconnect'
                    ev_is_init = False
                else:
                    continue
                
                events_list.append({
                    'timestamp':          display_time,
                    'timestamp_raw':      parsed['time_created_str'],
                    'username':           user_name,
                    'ip_address':         ip_addr,
                    'auth_type':          'RDP/MSTSC',
                    'status':             ev_status,
                    'event_id':           event_id,
                    'session_id':         session_id,
                    'rdp_action':         ev_action,
                    'is_initiation_event': ev_is_init,
                    'log_channel':        'TermSvcs-LocalSessionMgr',
                    'access_type':        'rdp',
                    'details':            ev_details,
                    'raw_xml':            xml_str
                })
            except Exception as ex:
                logger.warning(f"Error parsing TerminalServices event: {ex}")
    
    logger.info(f"Retrieved {len(events_list)} RDP events from TerminalServices Log.")
    return events_list


def get_all_remote_access_events(days: int = 30) -> tuple[list[dict], str, bool]:
    """
    Unified orchestrator that fetches both WinRM and RDP/MSTSC access events.
    Returns:
        tuple: (events_list, method_used, is_admin_status)
    """
    is_elevated = is_admin()
    all_events = []
    methods_used = []
    
    # --- WinRM Events ---
    winrm_sec = []
    if is_elevated:
        try:
            winrm_sec = get_winrm_events_from_security(days)
            for e in winrm_sec:
                e.setdefault('access_type', 'winrm')
            all_events.extend(winrm_sec)
            methods_used.append("WinRM-Security")
        except Exception as e:
            logger.warning(f"WinRM Security log query failed: {e}")
    
    try:
        winrm_op = get_winrm_events_from_operational(days)
        for e in winrm_op:
            e.setdefault('access_type', 'winrm')
        # When admin and Security log returned successful WinRM events, 
        # only include event 142 failures from operational to avoid duplication.
        if is_elevated and any(e['status'] == 'Success' for e in winrm_sec):
            winrm_op = [e for e in winrm_op if e['event_id'] == 142]
        all_events.extend(winrm_op)
        methods_used.append("WinRM-Operational")
    except Exception as e:
        logger.warning(f"WinRM Operational log query failed: {e}")
    
    # --- RDP/MSTSC Events ---
    rdp_sec = []
    if is_elevated:
        try:
            rdp_sec = get_rdp_events_from_security(days)
            all_events.extend(rdp_sec)
            methods_used.append("RDP-Security")
        except Exception as e:
            logger.warning(f"RDP Security log query failed: {e}")
    
    try:
        rdp_ts = get_rdp_events_from_termsvcs(days)
        # If running as admin and Security Log has successful RDP events,
        # exclude Event ID 21 (logon) from TermSvcs to avoid duplication with 4624.
        if is_elevated and any(e['status'] == 'Success' for e in rdp_sec):
            rdp_ts = [e for e in rdp_ts if e['event_id'] != 21]
        all_events.extend(rdp_ts)
        methods_used.append("RDP-TermSvcs")
    except Exception as e:
        logger.warning(f"RDP TermSvcs log query failed: {e}")
    
    # Sort all combined events by timestamp descending
    all_events.sort(key=lambda x: x['timestamp_raw'], reverse=True)
    
    mode = "Admin Mode" if is_elevated else "Limited User Mode"
    method_str = f"{', '.join(methods_used)} ({mode})" if methods_used else f"No accessible logs ({mode})"
    
    logger.info(f"Total remote access events fetched: {len(all_events)} via {method_str}")
    return all_events, method_str, is_elevated


def export_events_to_csv(events: list[dict], filepath: str) -> bool:
    """Export the list of parsed events to a CSV file using Pandas."""
    if not events:
        # Create empty CSV with headers
        df = pd.DataFrame(columns=[
            'Timestamp', 'Username', 'Source IP Address', 
            'Authentication Type', 'Status', 'Event ID', 
            'Log Source', 'Details'
        ])
    else:
        # Map list of dicts to DataFrame structure
        data = []
        for e in events:
            data.append({
                'Timestamp': e['timestamp'],
                'Username': e['username'],
                'Source IP Address': e['ip_address'],
                'Authentication Type': e['auth_type'],
                'Status': e['status'],
                'Event ID': e['event_id'],
                'Log Source': e['log_channel'],
                'Details': e['details']
            })
        df = pd.DataFrame(data)
        
    try:
        df.to_csv(filepath, index=False, encoding='utf-8')
        logger.info(f"Successfully exported {len(events)} events to {filepath}")
        return True
    except Exception as e:
        logger.error(f"Error exporting events to CSV: {e}")
        return False

# Quick test if run directly
if __name__ == "__main__":
    print(f"Running as Admin: {is_admin()}")
    print(f"WinRM Service Status: {get_winrm_service_status()}")
    events, method, admin = get_all_winrm_events(15)
    print(f"Method used: {method}")
    print(f"Total events found: {len(events)}")
    if events:
        print("Sample Event:")
        print(events[0])
