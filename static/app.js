// Application State
let currentEvents = [];
let sortColumn = "timestamp_raw";
let sortAscending = false;
let searchDebounceTimer = null;

// DOM Elements
const adminBadge = document.getElementById("admin-badge");
const serviceBadge = document.getElementById("service-badge");
const btnRelaunch = document.getElementById("btn-relaunch");
const fallbackBanner = document.getElementById("fallback-banner");

const valTotal = document.getElementById("val-total");
const valSuccess = document.getElementById("val-success");
const valFailed = document.getElementById("val-failed");
const valWinrm = document.getElementById("val-winrm");
const valRdp   = document.getElementById("val-rdp");
const logCount = document.getElementById("log-count");

const searchInput = document.getElementById("search-input");
const timeFilter = document.getElementById("time-filter");
const statusFilter = document.getElementById("status-filter");
const timeOfDayFilter = document.getElementById("time-of-day-filter");
const accessTypeFilter = document.getElementById("access-type-filter");
const btnExport = document.getElementById("btn-export");

const eventsBody = document.getElementById("events-body");
const loadingOverlay = document.getElementById("loading-overlay");
const emptyOverlay = document.getElementById("empty-overlay");

const detailModal = document.getElementById("detail-modal");
const modalCloseBtn = document.getElementById("modal-close-btn");
const tabButtons = document.querySelectorAll(".tab-btn");
const tabContents = document.querySelectorAll(".tab-content");
const detailFieldsContainer = document.getElementById("detail-fields-container");
const xmlCodeBlock = document.getElementById("xml-code-block");
const btnCopyXml = document.getElementById("btn-copy-xml");
const sessionSummaryContainer = document.getElementById("session-summary-container");
const toastContainer = document.getElementById("toast-container");

// Live Monitor DOM refs
const liveDot          = document.getElementById("live-dot");
const liveLabel        = document.getElementById("live-label");
const livePanel        = document.getElementById("live-panel");
const livePanelBody    = document.getElementById("live-panel-body");
const livePanelClose   = document.getElementById("live-panel-close");
const livePanelBackdrop = document.getElementById("live-panel-backdrop");
const liveEmpty        = document.getElementById("live-empty");
const notifBanner      = document.getElementById("notif-banner");
const btnAllowNotif    = document.getElementById("btn-allow-notif");
const btnDismissNotif  = document.getElementById("btn-dismiss-notif");

// Live Monitor State
let liveMonitorInterval = null;
let liveAlertCount = 0;

// Initialize Application
document.addEventListener("DOMContentLoaded", () => {
    fetchSystemStatus();
    fetchEvents();
    setupEventListeners();
    startLiveMonitor();
    requestNotificationPermission();
});

// Event Listeners Configuration
function setupEventListeners() {
    // Filter modifications
    timeFilter.addEventListener("change", () => fetchEvents());
    statusFilter.addEventListener("change", () => fetchEvents());
    timeOfDayFilter.addEventListener("change", () => fetchEvents());
    accessTypeFilter.addEventListener("change", () => fetchEvents());
    
    // Realtime search with debounce (250ms)
    searchInput.addEventListener("input", () => {
        clearTimeout(searchDebounceTimer);
        searchDebounceTimer = setTimeout(() => fetchEvents(), 250);
    });

    // Live panel open: click the monitor status indicator
    document.getElementById("live-monitor-status").addEventListener("click", openLivePanel);

    // Live panel close
    livePanelClose.addEventListener("click", closeLivePanel);
    livePanelBackdrop.addEventListener("click", closeLivePanel);

    // Notification permission banner
    if (btnAllowNotif) btnAllowNotif.addEventListener("click", () => {
        Notification.requestPermission().then(p => {
            if (p === "granted") {
                notifBanner.style.display = "none";
                showToast("Desktop notifications enabled!", "success");
            }
        });
    });
    if (btnDismissNotif) btnDismissNotif.addEventListener("click", () => {
        notifBanner.style.display = "none";
    });

    // CSV Export trigger
    btnExport.addEventListener("click", triggerExport);

    // Admin elevation request
    btnRelaunch.addEventListener("click", requestElevation);

    // Modal Close handlers
    modalCloseBtn.addEventListener("click", closeModal);
    window.addEventListener("click", (e) => {
        if (e.target === detailModal) closeModal();
    });

    // Modal Tab navigation
    tabButtons.forEach(btn => {
        btn.addEventListener("click", () => {
            tabButtons.forEach(b => b.classList.remove("active"));
            tabContents.forEach(c => c.style.display = "none");
            
            btn.classList.add("active");
            const targetTab = btn.getAttribute("data-tab");
            document.getElementById(targetTab).style.display = "block";
        });
    });

    // Copy XML to clipboard
    btnCopyXml.addEventListener("click", copyXmlToClipboard);

    // Table Header Sorting handlers
    const headers = document.querySelectorAll("th.sortable");
    headers.forEach(header => {
        header.addEventListener("click", () => {
            const column = header.getAttribute("data-sort");
            if (sortColumn === column) {
                sortAscending = !sortAscending;
            } else {
                sortColumn = column;
                sortAscending = true;
            }
            
            // Update UI sort markers
            headers.forEach(h => {
                const arrow = h.querySelector(".sort-arrow");
                if (arrow) {
                    arrow.className = "sort-arrow";
                    if (h.getAttribute("data-sort") === sortColumn) {
                        arrow.classList.add(sortAscending ? "asc" : "desc");
                    }
                }
            });

            // Perform sort and refresh table render
            sortAndRenderEvents();
        });
    });
}

// Toast Notification Engine
function showToast(message, type = "success") {
    const toast = document.createElement("div");
    toast.className = `toast ${type}`;
    
    // SVG icons based on toast type
    let iconSvg = "";
    if (type === "success") {
        iconSvg = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" class="btn-icon"><polyline points="20 6 9 17 4 12"></polyline></svg>`;
    } else if (type === "error") {
        iconSvg = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" class="btn-icon"><circle cx="12" cy="12" r="10"></circle><line x1="15" y1="9" x2="9" y2="15"></line><line x1="9" y1="9" x2="15" y2="15"></line></svg>`;
    } else {
        iconSvg = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" class="btn-icon"><circle cx="12" cy="12" r="10"></circle><line x1="12" y1="8" x2="12" y2="12"></line><line x1="12" y1="16" x2="12.01" y2="16"></line></svg>`;
    }

    toast.innerHTML = `${iconSvg} <span>${message}</span>`;
    toastContainer.appendChild(toast);
    
    // Auto-destruct after 4 seconds
    setTimeout(() => {
        toast.style.animation = "fadeOut 0.3s forwards";
        setTimeout(() => {
            toast.remove();
        }, 300);
    }, 4000);
}

// Fetch System Status Metadata
async function fetchSystemStatus() {
    try {
        const response = await fetch("/api/status");
        if (!response.ok) throw new Error("Failed to load status configuration");
        
        const data = await response.json();
        
        // Update admin privilege status UI
        const chipAdminDot = document.getElementById('chip-admin-dot');
        if (data.is_admin) {
            adminBadge.textContent = "Admin";
            adminBadge.className = "chip-label";
            if (chipAdminDot) { chipAdminDot.className = 'chip-dot chip-dot--green'; }
            btnRelaunch.style.display = "none";
            fallbackBanner.style.display = "none";
        } else {
            adminBadge.textContent = "Limited";
            adminBadge.className = "chip-label";
            if (chipAdminDot) { chipAdminDot.className = 'chip-dot chip-dot--amber'; }
            btnRelaunch.style.display = "inline-flex";
            fallbackBanner.style.display = "flex";
        }

        // Update WinRM service status UI
        const chipWinrmDot = document.getElementById('chip-winrm-dot');
        serviceBadge.textContent = data.winrm_service_status;
        serviceBadge.className = "chip-label";
        if (data.winrm_service_status === "Running") {
            if (chipWinrmDot) chipWinrmDot.className = 'chip-dot chip-dot--green';
        } else if (data.winrm_service_status === "Stopped") {
            if (chipWinrmDot) chipWinrmDot.className = 'chip-dot chip-dot--red';
        } else {
            if (chipWinrmDot) chipWinrmDot.className = 'chip-dot chip-dot--amber';
        }
    } catch (error) {
        console.error("Status fetch error:", error);
        showToast("Failed to connect to backend server", "error");
    }
}

// Fetch Event logs from API
async function fetchEvents() {
    // Show spinner overlay
    loadingOverlay.style.display = "flex";
    emptyOverlay.style.display = "none";
    
    const days       = timeFilter.value;
    const search     = searchInput.value;
    const status     = statusFilter.value;
    const timeRange  = timeOfDayFilter ? timeOfDayFilter.value : "";
    const accessType = accessTypeFilter ? accessTypeFilter.value : "all";

    try {
        const url = `/api/events?days=${days}&search=${encodeURIComponent(search)}&status=${encodeURIComponent(status)}&time_range=${encodeURIComponent(timeRange)}&access_type=${encodeURIComponent(accessType)}`;
        const response = await fetch(url);
        if (!response.ok) throw new Error("Log query failed");
        
        const data = await response.json();
        
        // Populate stats metrics
        valTotal.textContent = data.meta.total_attempts;
        valSuccess.textContent = data.meta.successful_connections;
        valFailed.textContent = data.meta.failed_connections;
        if (valWinrm) valWinrm.textContent = data.meta.winrm_connections ?? "-";
        if (valRdp)   valRdp.textContent   = data.meta.rdp_connections   ?? "-";
        
        logCount.textContent = `${data.records.length} events — last ${days} day(s)`;
        
        // Store and render records list
        currentEvents = data.records;
        sortAndRenderEvents();

        // Update metric bar fills
        const total = data.meta.total_attempts || 1;
        const _setBar = (id, pct) => {
            const el = document.getElementById(id);
            if (el) el.style.width = Math.min(100, Math.max(0, pct)) + '%';
        };
        _setBar('bar-total',   100);
        _setBar('bar-success', (data.meta.successful_connections / total) * 100);
        _setBar('bar-failed',  (data.meta.failed_connections    / total) * 100);
        const typeTotal = (data.meta.winrm_connections + data.meta.rdp_connections) || 1;
        _setBar('bar-winrm', (data.meta.winrm_connections / typeTotal) * 100);
        _setBar('bar-rdp',   (data.meta.rdp_connections   / typeTotal) * 100);
        
    } catch (error) {
        console.error("Events fetch error:", error);
        showToast("Error querying Windows logs", "error");
        loadingOverlay.style.display = "none";
    }
}

// Handle client-side sorting and table render
function sortAndRenderEvents() {
    loadingOverlay.style.display = "flex";
    
    // Sort array in memory
    currentEvents.sort((a, b) => {
        let valA = a[sortColumn];
        let valB = b[sortColumn];
        
        // Handle numeric or string types
        if (typeof valA === "string") {
            valA = valA.toLowerCase();
            valB = valB.toLowerCase();
        }
        
        if (valA < valB) return sortAscending ? -1 : 1;
        if (valA > valB) return sortAscending ? 1 : -1;
        return 0;
    });

    // Clear events
    eventsBody.innerHTML = "";
    
    if (currentEvents.length === 0) {
        loadingOverlay.style.display = "none";
        emptyOverlay.style.display = "flex";
        return;
    }

    // Populate rows
    currentEvents.forEach((event, index) => {
        const tr = document.createElement("tr");
        
        const statusClass = event.status === "Success" ? "badge-success" : "badge-danger";
        const accessType = event.access_type || "winrm";
        const accessClass = accessType === "rdp" ? "badge-orange" : "badge-purple";
        const accessLabel = accessType === "rdp" ? "RDP" : "WINRM";
        const channelShort = (event.log_channel || '').replace('Microsoft-Windows-', '');
        
        tr.innerHTML = `
            <td class="col-ts">${escapeHtml(event.timestamp)}</td>
            <td class="col-id">${escapeHtml(event.username)}</td>
            <td class="col-ip">${escapeHtml(event.ip_address)}</td>
            <td><span class="badge badge-info">${escapeHtml(event.auth_type)}</span></td>
            <td><span class="badge ${statusClass}">${escapeHtml(event.status)}</span></td>
            <td><span class="badge ${accessClass}">${accessLabel}</span></td>
            <td><span class="badge badge-info" style="font-size:0.55rem;letter-spacing:0.04em">${escapeHtml(channelShort)}</span></td>
            <td><button class="btn-inspect" onclick="inspectEvent(${index})">INSPECT</button></td>
        `;
        eventsBody.appendChild(tr);
    });

    loadingOverlay.style.display = "none";
    emptyOverlay.style.display = "none";
}

// Export CSV trigger
function triggerExport() {
    const days       = timeFilter.value;
    const search     = searchInput.value;
    const status     = statusFilter.value;
    const timeRange  = timeOfDayFilter ? timeOfDayFilter.value : "";
    const accessType = accessTypeFilter ? accessTypeFilter.value : "all";
    
    const downloadUrl = `/api/export?days=${days}&search=${encodeURIComponent(search)}&status=${encodeURIComponent(status)}&time_range=${encodeURIComponent(timeRange)}&access_type=${encodeURIComponent(accessType)}`;
    
    showToast("Preparing CSV export download...", "info");
    window.location.href = downloadUrl;
}

// Request UAC Relaunch Admin privileges
async function requestElevation() {
    showToast("Requesting Administrator permissions. UAC prompt will appear shortly...", "warning");
    btnRelaunch.disabled = true;
    btnRelaunch.textContent = "Requesting...";
    
    try {
        const response = await fetch("/api/relaunch", { method: "POST" });
        const data = await response.json();
        
        if (data.status === "success") {
            showToast("UAC prompt triggered! Approve it in the taskbar. Server restarting...", "success");
            // Display full screen reloading placeholder with countdown
            let countdown = 6;
            const overlayHtml = () => `
                <div style="position:fixed;inset:0;background:var(--bg);z-index:9999;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:1.1rem;font-family:var(--mono);">
                    <div class="cyber-spinner" style="width:44px;height:44px;"></div>
                    <h2 style="color:var(--cyan);font-size:0.9rem;letter-spacing:0.15em">ELEVATING PRIVILEGES</h2>
                    <p style="color:var(--text-muted);font-size:0.7rem;letter-spacing:0.06em">Approve the UAC prompt in the Windows taskbar.</p>
                    <p style="color:var(--text-muted);font-size:0.65rem;letter-spacing:0.04em">Reconnecting in <span id="countdown-val">${countdown}</span>s...</p>
                </div>
            `;
            document.body.innerHTML = overlayHtml();
            document.body.style.display = "flex";
            
            // Tick countdown
            const ticker = setInterval(() => {
                countdown--;
                const el = document.getElementById("countdown-val");
                if (el) el.textContent = countdown;
                if (countdown <= 0) clearInterval(ticker);
            }, 1000);
            
            // Poll API to check when server comes back online
            setTimeout(checkServerStatusAndReload, 4000);
        } else if (data.status === "ignored") {
            showToast("Already running as Administrator!", "info");
            btnRelaunch.disabled = false;
            btnRelaunch.innerHTML = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" class="btn-icon"><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"></path></svg> Elevate to Admin`;
        } else {
            showToast(data.message || "Failed to trigger UAC elevation.", "error");
            btnRelaunch.disabled = false;
            btnRelaunch.innerHTML = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" class="btn-icon"><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"></path></svg> Elevate to Admin`;
        }
    } catch (error) {
        console.error("UAC relaunch trigger error:", error);
        showToast("Error requesting Admin elevation.", "error");
        btnRelaunch.disabled = false;
        btnRelaunch.innerHTML = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" class="btn-icon"><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"></path></svg> Elevate to Admin`;
    }
}

// Poll server until online, then reload window
async function checkServerStatusAndReload() {
    try {
        const response = await fetch("/api/status");
        if (response.ok) {
            window.location.reload();
        } else {
            setTimeout(checkServerStatusAndReload, 1500);
        }
    } catch (e) {
        setTimeout(checkServerStatusAndReload, 1500);
    }
}

// Inspect details of specific event
window.inspectEvent = async function(index) {
    const event = currentEvents[index];
    if (!event) return;

    const isRdpSession = event.access_type === 'rdp' && event.session_id;
    const tabBtnSummary  = document.getElementById('tab-btn-summary');
    const tabSummaryDiv  = document.getElementById('tab-session-summary');
    const tabFieldsBtn   = document.querySelector('.tab-btn[data-tab="tab-fields"]');

    // --- Reset all tabs ---
    document.querySelectorAll('.tab-btn').forEach(b => b.classList.remove('active'));
    document.querySelectorAll('.tab-content').forEach(c => c.style.display = 'none');

    if (isRdpSession) {
        // Show Summary tab first for RDP sessions
        tabBtnSummary.style.display = '';
        tabBtnSummary.classList.add('active');
        tabSummaryDiv.style.display = 'block';

        // Show loading state in summary
        sessionSummaryContainer.innerHTML = `
            <div style="display:flex;align-items:center;gap:0.75rem;padding:1.5rem;color:var(--text-muted);font-family:var(--mono);font-size:0.7rem;letter-spacing:0.08em">
                <div class="cyber-spinner" style="width:20px;height:20px;border-width:2px"></div>
                <span>LOADING SESSION DATA...</span>
            </div>`;

        // Fetch session data
        try {
            const days = timeFilter.value;
            const res  = await fetch(`/api/session-events?session_id=${encodeURIComponent(event.session_id)}&timestamp_raw=${encodeURIComponent(event.timestamp_raw || '')}&event_id=${encodeURIComponent(event.event_id || '')}&days=${days}`);
            const data = await res.json();
            renderSessionSummary(data.summary, data.events);
        } catch(e) {
            sessionSummaryContainer.innerHTML = `<p style="color:var(--danger);padding:1.5rem">Failed to load session details.</p>`;
            console.error('Session events fetch error:', e);
        }
    } else {
        // WinRM / non-session event: hide Summary tab, default to Parsed Fields
        tabBtnSummary.style.display = 'none';
        tabFieldsBtn.classList.add('active');
        document.getElementById('tab-fields').style.display = 'block';
    }

    // --- Populate Parsed Fields (always available) ---
    detailFieldsContainer.innerHTML = '';
    const fields = [
        { label: "Timestamp (Local)",   value: event.timestamp },
        { label: "Username",            value: event.username },
        { label: "Source IP Address",   value: event.ip_address },
        { label: "Authentication Type", value: event.auth_type },
        { label: "Access Type",         value: (event.access_type || 'winrm').toUpperCase() },
        { label: "Logon Status",        value: event.status },
        { label: "Event ID",            value: event.event_id },
        { label: "Session ID",          value: event.session_id || 'N/A' },
        { label: "RDP Action",          value: event.rdp_action || 'N/A' },
        { label: "Log Channel Source",  value: event.log_channel },
        { label: "Details Summary",     value: event.details }
    ];
    fields.forEach(f => {
        const item = document.createElement('div');
        item.className = 'field-card';
        item.innerHTML = `
            <span class="field-label">${escapeHtml(f.label)}</span>
            <span class="field-value">${escapeHtml(String(f.value ?? 'N/A'))}</span>
        `;
        detailFieldsContainer.appendChild(item);
    });

    // --- Populate Raw XML ---
    xmlCodeBlock.textContent = formatXml(event.raw_xml);

    // Open Modal
    detailModal.style.display = 'flex';
};

/**
 * Render the Session Summary tab content.
 * summary: { username, ip_address, login_time, logout_time, duration, is_active }
 * relatedEvents: array of all raw events for this session (sorted chronologically)
 */
function renderSessionSummary(summary, relatedEvents) {
    const logoutDisplay   = summary.is_active ? 'Active Session' : (summary.logout_time  || 'N/A');
    const durationDisplay = summary.is_active ? 'Running'        : (summary.duration     || 'N/A');
    const statusBadge     = summary.is_active
        ? '<span class="badge badge-success">● Active</span>'
        : '<span class="badge badge-warning">Ended</span>';

    const summaryCard = `
        <div class="session-summary-card">
            <div class="sscard-header">
                <div class="sscard-title">Session Overview</div>
                ${statusBadge}
            </div>
            <div class="ss-grid">
                <div class="ss-row">
                    <span class="ss-label">Username</span>
                    <span class="ss-value">${escapeHtml(summary.username || 'Unknown')}</span>
                </div>
                <div class="ss-row">
                    <span class="ss-label">Source IP</span>
                    <span class="ss-value"><code>${escapeHtml(summary.ip_address || 'Unknown')}</code></span>
                </div>
                <div class="ss-divider"></div>
                <div class="ss-row">
                    <span class="ss-label">Login Time</span>
                    <span class="ss-value ss-time">${escapeHtml(summary.login_time || 'Unknown')}</span>
                </div>
                <div class="ss-row">
                    <span class="ss-label">Logout Time</span>
                    <span class="ss-value ss-time ${summary.is_active ? 'ss-active' : ''}">${escapeHtml(logoutDisplay)}</span>
                </div>
                <div class="ss-row">
                    <span class="ss-label">Total Duration</span>
                    <span class="ss-value ss-dur ${summary.is_active ? 'ss-active' : ''}">${escapeHtml(durationDisplay)}</span>
                </div>
            </div>
        </div>`;

    sessionSummaryContainer.innerHTML = summaryCard;
}

// switchView is a no-op — layout is now single unified view (no dual tabs)
window.switchView = function() {};

// fetchSessions is a no-op — session detail is shown inside Inspect modal
window.fetchSessions = function() {};

// Close Modal dialog
function closeModal() {
    detailModal.style.display = "none";
}


// Copy raw XML helper
function copyXmlToClipboard() {
    const xmlText = xmlCodeBlock.textContent;
    navigator.clipboard.writeText(xmlText)
        .then(() => {
            showToast("Raw XML copied to clipboard!", "success");
        })
        .catch(err => {
            console.error("Clipboard copy error:", err);
            showToast("Failed to copy XML", "error");
        });
}

// HTML Escaper utility
function escapeHtml(str) {
    if (!str) return "";
    return str
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;")
        .replace(/'/g, "&#039;");
}

// XML Formatter utility
function formatXml(xml) {
    if (!xml) return "";
    let formatted = '';
    let reg = /(>)(<)(\/*)/g;
    xml = xml.replace(reg, '$1\r\n$2$3');
    let pad = 0;
    xml.split('\r\n').forEach(node => {
        let indent = 0;
        if (node.match(/.+<\/\w[^>]*>$/)) {
            indent = 0;
        } else if (node.match(/^<\/\w/)) {
            if (pad !== 0) pad -= 1;
        } else if (node.match(/^<\w([^>]*[^\/])?>.*$/)) {
            indent = 1;
        } else {
            indent = 0;
        }

        let padding = '';
        for (let i = 0; i < pad; i++) {
            padding += '    ';
        }

        formatted += padding + node + '\r\n';
        pad += indent;
    });

    return formatted.trim();
}

// ─── Live Connection Monitor ───────────────────────────────────────────────────

/**
 * Request browser notification permission and show the banner if not yet granted.
 */
function requestNotificationPermission() {
    if (!('Notification' in window)) return;
    if (Notification.permission === 'default') {
        // Show subtle banner after 3 seconds
        setTimeout(() => { if (notifBanner) notifBanner.style.display = 'flex'; }, 3000);
    }
}

/**
 * Fire a native browser (desktop) notification.
 */
function showDesktopNotification(title, body, icon) {
    if (!('Notification' in window) || Notification.permission !== 'granted') return;
    try {
        const n = new Notification(title, {
            body,
            icon: icon || undefined,
            badge: undefined,
            tag: 'remote-access-alert',   // replaces previous if still showing
            requireInteraction: true       // stays until user dismisses
        });
        n.onclick = () => { window.focus(); openLivePanel(); n.close(); };
    } catch(e) {
        console.warn('Desktop notification failed:', e);
    }
}

/**
 * Initialise live monitoring.
 * First call hits /api/live-check to set the server-side baseline,
 * then polls every 30 seconds.
 */
async function startLiveMonitor() {
    setMonitorState('initializing');
    try {
        // Baseline call (server ignores history on first call)
        await fetch('/api/live-check');
        setMonitorState('active');
    } catch(e) {
        console.warn('Live monitor init failed:', e);
        setMonitorState('error');
        return;
    }

    // Poll every 30 seconds
    liveMonitorInterval = setInterval(pollLiveConnections, 30_000);
}

/**
 * Poll the server for new connections and react.
 */
async function pollLiveConnections() {
    try {
        const res  = await fetch('/api/live-check');
        const data = await res.json();
        setMonitorState('active');

        if (data.new_events && data.new_events.length > 0) {
            handleNewConnections(data.new_events);
        }
    } catch(e) {
        console.warn('Live check poll failed:', e);
        setMonitorState('error');
    }
}

/**
 * Handle newly detected connection events.
 */
function handleNewConnections(events) {
    liveAlertCount += events.length;

    // Update header dot badge
    if (liveLabel) liveLabel.textContent = `${liveAlertCount} Alert${liveAlertCount !== 1 ? 's' : ''}`;

    events.forEach(ev => {
        const accessLabel = (ev.access_type || 'winrm') === 'rdp' ? 'RDP/MSTSC' : 'WinRM';
        const isRdp = (ev.access_type || 'winrm') === 'rdp';
        const statusOk = ev.status === 'Success';

        // ── In-app toast ──
        showToast(
            `🚨 ${accessLabel} ${ev.status}: ${ev.username} from ${ev.ip_address}`,
            statusOk ? 'warning' : 'error'
        );

        // ── Desktop notification ──
        showDesktopNotification(
            `⚠️ Remote Access Detected — ${accessLabel}`,
            `User: ${ev.username}\nFrom: ${ev.ip_address}\nTime: ${ev.timestamp}\nStatus: ${ev.status}`
        );

        // ── Add a card to the live panel ──
        injectAlertCard(ev, accessLabel, isRdp, statusOk);
    });

    // Auto-open the live panel on first alert
    if (!livePanel.classList.contains('open')) {
        openLivePanel();
    }

    // Refresh the main table too
    fetchEvents();
}

/**
 * Inject a styled alert card into the live panel.
 */
function injectAlertCard(ev, accessLabel, isRdp, statusOk) {
    if (liveEmpty) liveEmpty.style.display = 'none';

    const card = document.createElement('div');
    card.className = `live-card ${statusOk ? 'live-card-warn' : 'live-card-danger'}`;
    card.innerHTML = `
        <div class="live-card-header">
            <span class="badge ${isRdp ? 'badge-orange' : 'badge-purple'}" style="font-size:0.72rem">${escapeHtml(accessLabel)}</span>
            <span class="badge ${statusOk ? 'badge-warning' : 'badge-danger'}" style="font-size:0.72rem">${escapeHtml(ev.status)}</span>
            <span class="live-card-time">${escapeHtml(ev.timestamp)}</span>
        </div>
        <div class="live-card-ip">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" style="width:16px;height:16px;flex-shrink:0">
                <path d="M21 10c0 7-9 13-9 13s-9-6-9-13a9 9 0 0 1 18 0z"></path>
                <circle cx="12" cy="10" r="3"></circle>
            </svg>
            <strong>${escapeHtml(ev.ip_address)}</strong>
        </div>
        <div class="live-card-user">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" style="width:16px;height:16px;flex-shrink:0">
                <path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2"></path>
                <circle cx="12" cy="7" r="4"></circle>
            </svg>
            <span>${escapeHtml(ev.username)}</span>
        </div>
        <div class="live-card-detail">${escapeHtml(ev.details || '')}</div>
    `;

    // Prepend (newest first)
    livePanelBody.insertBefore(card, livePanelBody.firstChild);
}

function openLivePanel() {
    livePanel.classList.add('open');
    livePanelBackdrop.style.display = 'block';
    // Reset badge once user opens panel
    liveAlertCount = 0;
    if (liveLabel) liveLabel.textContent = 'Monitoring';
}

function closeLivePanel() {
    livePanel.classList.remove('open');
    livePanelBackdrop.style.display = 'none';
}

// ─── View Toggle (Audit Logs / Sessions) ────────────────────────────────────

let currentView = 'logs';

window.switchView = function(view) {
    currentView = view;
    document.getElementById('view-logs').style.display     = view === 'logs'     ? 'block' : 'none';
    document.getElementById('view-sessions').style.display = view === 'sessions' ? 'block' : 'none';
    document.getElementById('tab-logs').classList.toggle('active',     view === 'logs');
    document.getElementById('tab-sessions').classList.toggle('active', view === 'sessions');

    if (view === 'sessions') fetchSessions();
};

// ─── Sessions Fetch & Render ─────────────────────────────────────────────────

window.fetchSessions = async function() {
    const days = timeFilter.value;
    const grid = document.getElementById('sessions-grid');
    const countEl = document.getElementById('sessions-count');
    const loadEl = document.getElementById('sessions-loading');

    // Show loading state
    grid.innerHTML = '';
    const spinner = document.createElement('div');
    spinner.className = 'table-overlay';
    spinner.style.cssText = 'position:relative;min-height:180px;display:flex;';
    spinner.innerHTML = '<div class="spinner"></div><p>Building session timelines...</p>';
    grid.appendChild(spinner);
    if (countEl) countEl.textContent = 'Loading...';

    try {
        const res  = await fetch(`/api/sessions?days=${days}`);
        const data = await res.json();
        renderSessions(data.sessions || []);
        if (countEl) {
            const active = (data.sessions || []).filter(s => s.is_active).length;
            countEl.textContent = `${data.total_sessions} session(s) — ${active} currently active`;
        }
    } catch(e) {
        grid.innerHTML = '<p style="color:var(--danger);padding:2rem">Failed to load sessions.</p>';
        console.error('Sessions fetch error:', e);
    }
};

function renderSessions(sessions) {
    const grid = document.getElementById('sessions-grid');
    grid.innerHTML = '';

    if (!sessions.length) {
        grid.innerHTML = `
            <div style="text-align:center;padding:3rem;color:var(--text-muted)">
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" style="width:56px;height:56px;color:#334155;margin-bottom:1rem"><rect x="2" y="3" width="20" height="14" rx="2"></rect><line x1="8" y1="21" x2="16" y2="21"></line><line x1="12" y1="17" x2="12" y2="21"></line></svg>
                <h3 style="margin-bottom:0.5rem">No RDP Sessions Found</h3>
                <p style="font-size:0.85rem">No consolidated session data available for the selected time range.</p>
            </div>`;
        return;
    }

    sessions.forEach(s => {
        const isActive = s.is_active;
        const statusClass = isActive ? 'session-active' : 'session-ended';
        const statusBadge = isActive
            ? '<span class="badge badge-success" style="animation:livePulse 2s infinite">● Active</span>'
            : `<span class="badge badge-warning">${escapeHtml(s.status)}</span>`;

        const connectRow = s.connect_time
            ? `<div class="sess-row"><span class="sess-lbl">🔌 Connected</span><span class="sess-val">${escapeHtml(s.connect_time)}</span></div>`
            : `<div class="sess-row"><span class="sess-lbl">🔌 Connected</span><span class="sess-val" style="color:var(--text-dark)">Before log window</span></div>`;

        const disconnectRow = s.disconnect_time
            ? `<div class="sess-row"><span class="sess-lbl">${s.status === 'Logged Off' ? '🚪' : '⏏️'} ${escapeHtml(s.status)}</span><span class="sess-val">${escapeHtml(s.disconnect_time)}</span></div>`
            : `<div class="sess-row"><span class="sess-lbl">⏏️ End</span><span class="sess-val" style="color:var(--success)">Still active</span></div>`;

        const durationRow = s.duration
            ? `<div class="sess-row"><span class="sess-lbl">⏱ Duration</span><span class="sess-val sess-duration">${escapeHtml(s.duration)}</span></div>`
            : '';

        const card = document.createElement('div');
        card.className = `session-card ${statusClass}`;
        card.innerHTML = `
            <div class="sess-header">
                <div class="sess-ip">${escapeHtml(s.ip_address)}</div>
                ${statusBadge}
            </div>
            <div class="sess-user">
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" style="width:14px;height:14px"><path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2"></path><circle cx="12" cy="7" r="4"></circle></svg>
                ${escapeHtml(s.username)}
                <span class="sess-sid">Session ID: ${escapeHtml(s.session_id || 'N/A')}</span>
            </div>
            <div class="sess-timeline">
                ${connectRow}
                ${disconnectRow}
                ${durationRow}
            </div>`;
        grid.appendChild(card);
    });
}

function setMonitorState(state) {
    if (!liveDot) return;
    liveDot.className = 'live-dot'; // reset
    if (state === 'active') {
        liveDot.classList.add('live-dot-active');
        if (liveLabel && liveAlertCount === 0) liveLabel.textContent = 'Monitoring';
    } else if (state === 'initializing') {
        liveDot.classList.add('live-dot-idle');
        if (liveLabel) liveLabel.textContent = 'Initializing';
    } else if (state === 'error') {
        liveDot.classList.add('live-dot-error');
        if (liveLabel) liveLabel.textContent = 'Monitor Error';
    }
}
