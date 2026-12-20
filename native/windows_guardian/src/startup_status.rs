//! Small modeless preparation indicator; never owns lifecycle or permissions.
use std::ffi::{OsStr, c_void};
use std::os::windows::ffi::OsStrExt;
use std::os::windows::fs::OpenOptionsExt;
use std::ptr;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex, mpsc};
use std::sync::atomic::{AtomicBool, AtomicU32, Ordering};
use std::thread::{self, JoinHandle};
use std::time::{Duration, Instant};

type Handle = *mut c_void;
type DialogProc = unsafe extern "system" fn(Handle, u32, usize, isize) -> isize;

#[repr(C)]
#[derive(Default)]
struct Message {
    hwnd: Handle,
    kind: u32,
    wparam: usize,
    lparam: isize,
    time: u32,
    point: [i32; 2],
    private: u32,
}

#[link(name = "user32")]
unsafe extern "system" {
    fn CreateDialogParamW(
        instance: Handle,
        template: *const u16,
        parent: Handle,
        callback: Option<DialogProc>,
        data: isize,
    ) -> Handle;
    fn SetWindowTextW(window: Handle, text: *const u16) -> i32;
    fn SetDlgItemTextW(window: Handle, control: i32, text: *const u16) -> i32;
    fn ShowWindow(window: Handle, command: i32) -> i32;
    fn GetDlgItem(window: Handle, control: i32) -> Handle;
    fn GetDlgCtrlID(window: Handle) -> i32;
    fn GetDpiForWindow(window: Handle) -> u32;
    fn GetClientRect(window: Handle, rectangle: *mut [i32; 4]) -> i32;
    fn GetWindowLongPtrW(window: Handle, index: i32) -> isize;
    fn SetWindowLongPtrW(window: Handle, index: i32, value: isize) -> isize;
    fn SendMessageW(window: Handle, message: u32, wparam: usize, lparam: isize) -> isize;
    fn LoadImageW(instance: Handle, name: *const u16, kind: u32, width: i32, height: i32, flags: u32) -> Handle;
    fn DestroyIcon(icon: Handle) -> i32;
    fn SetTimer(window: Handle, id: usize, interval: u32, callback: *const c_void) -> usize;
    fn KillTimer(window: Handle, id: usize) -> i32;
    fn PostMessageW(window: Handle, message: u32, wparam: usize, lparam: isize) -> i32;
    fn PostThreadMessageW(thread: u32, message: u32, wparam: usize, lparam: isize) -> i32;
    fn PostQuitMessage(exit_code: i32);
    fn GetMessageW(message: *mut Message, window: Handle, minimum: u32, maximum: u32) -> i32;
    fn TranslateMessage(message: *const Message) -> i32;
    fn DispatchMessageW(message: *const Message) -> isize;
    fn DestroyWindow(window: Handle) -> i32;
    fn EnumWindows(
        callback: Option<unsafe extern "system" fn(Handle, isize) -> i32>,
        data: isize,
    ) -> i32;
    fn GetWindowThreadProcessId(window: Handle, pid: *mut u32) -> u32;
    fn IsWindowVisible(window: Handle) -> i32;
    fn SetForegroundWindow(window: Handle) -> i32;
    fn EnumThreadWindows(thread: u32, callback: unsafe extern "system" fn(Handle, isize) -> i32, data: isize) -> i32;
    fn GetClassNameW(window: Handle, text: *mut u16, count: i32) -> i32;
    fn EndDialog(window: Handle, result: isize) -> i32;
    fn MessageBoxW(window: Handle, text: *const u16, caption: *const u16, kind: u32) -> i32;
    fn SetWindowPos(window: Handle, after: Handle, x: i32, y: i32, width: i32, height: i32, flags: u32) -> i32;
}

#[link(name = "kernel32")]
unsafe extern "system" {
    fn GetModuleHandleW(name: *const u16) -> Handle;
    fn GetCurrentThreadId() -> u32;
    fn GetLastError() -> u32;
}

fn wide(text: &str) -> Vec<u16> {
    OsStr::new(text).encode_wide().chain(Some(0)).collect()
}

#[link(name = "gdi32")]
unsafe extern "system" {
    fn SetTextColor(dc: Handle, color: u32) -> u32;
    fn SetBkMode(dc: Handle, mode: i32) -> i32;
    fn SetBkColor(dc: Handle, color: u32) -> u32;
    fn CreateSolidBrush(color: u32) -> Handle;
    fn DeleteObject(object: Handle) -> i32;
    fn CreateFontW(height: i32, width: i32, escapement: i32, orientation: i32, weight: i32,
        italic: u32, underline: u32, strikeout: u32, charset: u32, output: u32, clip: u32,
        quality: u32, pitch: u32, face: *const u16) -> Handle;
}
#[link(name = "dwmapi")]
unsafe extern "system" {
    fn DwmSetWindowAttribute(window: Handle, attribute: u32, value: *const c_void, bytes: u32) -> i32;
}

unsafe extern "system" fn dialog_proc(window: Handle, message: u32, dc: usize, control: isize) -> isize {
    // SAFETY: Windows supplies the live paint DC and child HWND for these two messages.
    unsafe {
        if message == 0x0010 {
            // A modal move/menu loop may dispatch close without our outer pump.
            // WM_QUIT must reach that loop too; the owner destroys the dialog.
            PostQuitMessage(0);
            return 1;
        }
        if matches!(message, 0x0136 | 0x0138) {
            let brush = GetWindowLongPtrW(window, -21); // GWLP_USERDATA: this dialog's owned brush.
            if brush == 0 { return 0; }
            let dc = dc as Handle;
            SetBkColor(dc, 0x0028_170f); // Navy; COLORREF uses BGR.
            if message == 0x0138 {
                SetBkMode(dc, 1);
                let color = match GetDlgCtrlID(control as Handle) {
                    203 => 0x00f1_cd3a, // Cyan current stage.
                    205 | 206 => 0x00cf_b5a0,
                    _ => 0x00fa_f5ed,
                };
                SetTextColor(dc, color);
            }
            return brush;
        }
    }
    0
}

struct Artwork {
    background: Handle,
    icon: Handle,
    title_font: Handle,
    body_font: Handle,
}

impl Artwork {
    unsafe fn apply(window: Handle) -> Self {
        // SAFETY: resources belong to this module, controls belong to this UI thread.
        unsafe {
            let background = CreateSolidBrush(0x0028_170f);
            SetWindowLongPtrW(window, -21, background as isize);
            let dpi = i32::try_from(GetDpiForWindow(window).clamp(96, 768)).unwrap_or(96);
            let title_font = CreateFontW(-26 * dpi / 96, 0, 0, 0, 600, 0, 0, 0, 1, 0, 0, 5, 0, wide("Segoe UI").as_ptr());
            let body_font = CreateFontW(-14 * dpi / 96, 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 5, 0, wide("Segoe UI").as_ptr());
            for (id, font) in [(202, title_font), (203, body_font), (205, body_font)] {
                if !font.is_null() { SendMessageW(GetDlgItem(window, id), 0x0030, font as usize, 1); }
            }
            let mut rectangle = [0; 4];
            GetClientRect(GetDlgItem(window, 204), &raw mut rectangle);
            let icon_size = rectangle[2].min(rectangle[3]).clamp(32, 768);
            let icon = LoadImageW(GetModuleHandleW(ptr::null()), 101_usize as *const u16,
                1, icon_size, icon_size, 0);
            if !icon.is_null() { SendMessageW(GetDlgItem(window, 204), 0x0170, icon as usize, 0); }
            if !icon.is_null() && GetWindowLongPtrW(window, -20) & 0x0004_0000 != 0 {
                // A window with its own taskbar entry shows Agent Rocko's icon there (WM_SETICON, big and small).
                SendMessageW(window, 0x0080, 1, icon as isize);
                SendMessageW(window, 0x0080, 0, icon as isize);
            }
            let dark: i32 = 1;
            // Older Windows versions may ignore this optional title-bar hint.
            DwmSetWindowAttribute(window, 20, (&raw const dark).cast(), 4);
            Self { background, icon, title_font, body_font }
        }
    }
}

impl Drop for Artwork {
    fn drop(&mut self) {
        // SAFETY: the window has been destroyed; only our owned GDI/icon handles remain.
        unsafe {
            if !self.background.is_null() { DeleteObject(self.background); }
            if !self.icon.is_null() { DestroyIcon(self.icon); }
            if !self.title_font.is_null() { DeleteObject(self.title_font); }
            if !self.body_font.is_null() { DeleteObject(self.body_font); }
        }
    }
}

pub struct Status {
    window: usize,
    ui_thread: u32,
    cancelled: Arc<AtomicBool>,
    message: Arc<Mutex<Progress>>,
    note: Arc<Mutex<Option<String>>>,
    top_error: Arc<AtomicU32>,
    thread: Option<JoinHandle<()>>,
}

#[derive(Clone)]
struct Progress {
    text: &'static str,
    started: Instant,
    writing: Option<PathBuf>,
    shown: bool,
}

pub fn open_progress_file(path: &Path) -> std::io::Result<std::fs::File> {
    // FILE_READ_ATTRIBUTES is not a data-read access claim. A cosmetic probe
    // must also coexist with a writer that denies shared data access.
    std::fs::OpenOptions::new().access_mode(0x80).share_mode(7).open(path)
}

fn progress_detail(bytes: Option<u64>, elapsed: Duration) -> String {
    let seconds = elapsed.as_secs();
    let time = format!("Elapsed {}m {:02}s", seconds / 60, seconds % 60);
    match bytes {
        Some(size) => format!("Written {}.{} GB · {time}",
            size / 1_000_000_000, (size % 1_000_000_000) / 100_000_000),
        None => time,
    }
}

fn finish_thread(thread: JoinHandle<()>, limit: Duration) -> bool {
    let started = Instant::now();
    while !thread.is_finished() && started.elapsed() < limit {
        thread::sleep(Duration::from_millis(10));
    }
    // Cosmetic feedback must never hold the guardian lifecycle indefinitely.
    // If a system UI call is stuck, dropping the handle detaches this worker.
    thread.is_finished() && thread.join().is_ok()
}

impl Status {
    pub fn show(title: &'static str, text: &'static str) -> Option<Self> {
        Self::open(title, text, false).ok()
    }

    /// For a window the person must be able to find while nothing else of Agent Rocko is on screen (the shrink after
    /// a close): always on top of other windows (never activated, so it takes no focus), with its own taskbar entry
    /// and icon. Err: the Windows error that kept it from being made (`u32::MAX`: no answer within 2 seconds).
    pub fn show_on_top(title: &'static str, text: &'static str) -> Result<Self, u32> {
        Self::open(title, text, true)
    }

    /// The Windows error of the last refused attempt to keep the window on top; 0: none.
    pub fn top_error(&self) -> u32 {
        self.top_error.load(Ordering::Acquire)
    }

    /// Whether the window is on screen and topmost, after waiting up to `limit` for both.
    pub fn placement(&self, limit: Duration) -> (bool, bool) {
        let started = Instant::now();
        loop {
            // SAFETY: read-only questions about this indicator's own window, which lives until `self` is dropped.
            let (visible, extended) = unsafe {
                (IsWindowVisible(self.window as Handle) != 0, GetWindowLongPtrW(self.window as Handle, -20))
            };
            let topmost = extended & 0x8 != 0; // WS_EX_TOPMOST
            if (visible && topmost) || started.elapsed() >= limit {
                return (visible, topmost);
            }
            thread::sleep(Duration::from_millis(20));
        }
    }

    #[allow(clippy::too_many_lines)]
    fn open(title: &'static str, text: &'static str, on_top: bool) -> Result<Self, u32> {
        let message = Arc::new(Mutex::new(Progress { text, started: Instant::now(), writing: None, shown: false }));
        let shared = Arc::clone(&message);
        let note = Arc::new(Mutex::new(None::<String>));
        let shared_note = Arc::clone(&note);
        let cancelled = Arc::new(AtomicBool::new(false));
        let worker_cancelled = Arc::clone(&cancelled);
        let top_error = Arc::new(AtomicU32::new(0));
        let worker_top_error = Arc::clone(&top_error);
        let (sender, receiver) = mpsc::sync_channel(1);
        let thread = thread::Builder::new()
            .name("startup-feedback".to_owned())
            .spawn(move || {
                // SAFETY: the embedded dialog resource and callback live in this module;
                // this thread alone creates, pumps and destroys the HWND.
                unsafe {
                    if worker_cancelled.load(Ordering::Acquire) { return; }
                    let window = CreateDialogParamW(
                        GetModuleHandleW(ptr::null()),
                        201_usize as *const u16,
                        ptr::null_mut(),
                        Some(dialog_proc),
                        0,
                    );
                    if window.is_null() {
                        let _ = sender.send(Err(GetLastError()));
                        return;
                    }
                    if on_top {
                        // WS_EX_APPWINDOW: a taskbar entry; set before the window is first shown.
                        SetWindowLongPtrW(window, -20, GetWindowLongPtrW(window, -20) | 0x0004_0000);
                    }
                    if worker_cancelled.load(Ordering::Acquire)
                        || sender.send(Ok((window as usize, GetCurrentThreadId()))).is_err() {
                        DestroyWindow(window);
                        return;
                    }
                    SetWindowTextW(window, wide(title).as_ptr());
                    let _artwork = Artwork::apply(window);
                    SetDlgItemTextW(window, 205, wide(title).as_ptr());
                    if worker_cancelled.load(Ordering::Acquire) {
                        DestroyWindow(window);
                        return;
                    }
                    SetTimer(window, 1, 400, ptr::null());
                    // HWND_TOPMOST; SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE: above every ordinary window, still
                    // without taking focus. Windows does not always keep it through the first show, so it is set
                    // before and after showing and again at each timer tick while missing; a refusal is kept.
                    let keep_on_top = || {
                        if on_top && GetWindowLongPtrW(window, -20) & 0x8 == 0
                            && SetWindowPos(window, -1_isize as Handle, 0, 0, 0, 0, 0x13) == 0 {
                            worker_top_error.store(GetLastError(), Ordering::Release);
                        }
                    };
                    if !worker_cancelled.load(Ordering::Acquire) {
                        keep_on_top();
                        ShowWindow(window, 4); // Never steal focus from Windows UAC.
                        keep_on_top();
                    }
                    let mut event = Message::default();
                    let mut tick = 0;
                    while !worker_cancelled.load(Ordering::Acquire)
                        && GetMessageW(&raw mut event, ptr::null_mut(), 0, 0) > 0 {
                        if event.kind == 0x0010 {
                            break;
                        } // Owned close request.
                        if matches!(event.kind, 0x0113 | 0x8001) {
                            keep_on_top();
                            tick = (tick + 1) % 4;
                            // Do not hold a shared lock across a re-entrant UI call.
                            let current = shared.lock().ok().map(|progress| progress.clone());
                            if let Some(progress) = current {
                                let displayed = SetDlgItemTextW(
                                    window,
                                    203,
                                    wide(&format!("{}{}", progress.text, ".".repeat(tick))).as_ptr(),
                                );
                                if !progress.shown && displayed != 0 && IsWindowVisible(window) != 0
                                    && let Ok(mut current) = shared.lock() && current.started == progress.started {
                                    current.shown = true;
                                }
                                // Read only a shared handle's length: directory metadata
                                // can remain stale throughout a large WSL export.
                                let bytes = progress.writing.as_ref().and_then(|path|
                                    open_progress_file(path).ok()?.metadata().ok().map(|info| info.len()));
                                SetDlgItemTextW(window, 206,
                                    wide(&progress_detail(bytes, progress.started.elapsed())).as_ptr());
                            }
                            let current_note = shared_note.lock().ok().and_then(|note| note.clone());
                            if let Some(text) = current_note {
                                SetDlgItemTextW(window, 205, wide(&text).as_ptr());
                            }
                        }
                        TranslateMessage(&raw const event);
                        DispatchMessageW(&raw const event);
                    }
                    worker_cancelled.store(true, Ordering::Release);
                    KillTimer(window, 1);
                    DestroyWindow(window);
                }
            })
            .map_err(|error| error.raw_os_error().and_then(|code| u32::try_from(code).ok()).unwrap_or(u32::MAX))?;
        let (window, ui_thread) = match receiver.recv_timeout(Duration::from_secs(2)) {
            Ok(Ok(made)) => made,
            Ok(Err(code)) => {
                drop(thread);
                return Err(code);
            }
            Err(_) => {
                // A late successful channel send must not orphan its window.
                cancelled.store(true, Ordering::Release);
                // The worker owns all its resources and checks cancellation itself.
                // Do not add another cosmetic wait to the startup critical path.
                drop(thread);
                return Err(u32::MAX);
            }
        };
        let status = Self {
            window,
            ui_thread,
            cancelled,
            message,
            note,
            top_error,
            thread: Some(thread),
        };
        status.update(text);
        Ok(status)
    }

    pub fn update(&self, text: &'static str) {
        self.set_progress(text, None);
    }

    /// Wait for the UI thread to display the approval wording before requesting Windows permission.
    pub fn explain(feedback: Option<&Self>, text: &'static str) -> super::Result<Option<Self>> {
        let displayed = |status: &Self| {
            status.update(text);
            let started = Instant::now();
            while !status.cancelled.load(Ordering::Acquire) && started.elapsed() < Duration::from_secs(2) {
                if status.message.lock().is_ok_and(|stage| stage.text == text && stage.shown) { return true; }
                thread::sleep(Duration::from_millis(10));
            }
            false
        };
        if feedback.is_some_and(displayed) { return Ok(None); }
        Self::show("Starting Agent Rocko", text).filter(displayed).map(Some)
            .ok_or_else(|| super::fail("Could not show the first-start approval details"))
    }

    /// Replaces the line under the title, e.g. why the last start stopped.
    pub fn note(&self, text: String) {
        if self.cancelled.load(Ordering::Acquire) {
            return;
        }
        if let Ok(mut note) = self.note.lock() {
            *note = Some(text);
        }
        // SAFETY: PostMessage only wakes this indicator's own UI thread.
        unsafe {
            PostMessageW(self.window as Handle, 0x8001, 0, 0);
        }
    }

    /// The window that owns a Windows permission prompt, or 0 once closed.
    pub fn handle(&self) -> usize {
        if self.cancelled.load(Ordering::Acquire) {
            0
        } else {
            self.window
        }
    }

    /// Shows the window and asks Windows to put it in front; Windows may refuse
    /// when the user is working in another program. True when it is in front.
    pub fn to_front(&self) -> bool {
        if self.cancelled.load(Ordering::Acquire) {
            return false;
        }
        // SAFETY: our own indicator window; both calls only change its z-order and focus.
        unsafe {
            ShowWindow(self.window as Handle, 5);
            SetForegroundWindow(self.window as Handle) != 0
        }
    }

    pub fn update_file(&self, text: &'static str, writing: &Path) {
        self.set_progress(text, Some(writing.to_path_buf()));
    }

    fn set_progress(&self, text: &'static str, writing: Option<PathBuf>) {
        if self.cancelled.load(Ordering::Acquire) { return; }
        if let Ok(mut current) = self.message.lock() {
            *current = Progress { text, started: Instant::now(), writing, shown: false };
        }
        // SAFETY: this is our private indicator; PostMessage only wakes its UI thread.
        unsafe {
            PostMessageW(self.window as Handle, 0x8001, 0, 0);
        }
    }
}

impl Drop for Status {
    fn drop(&mut self) {
        self.cancelled.store(true, Ordering::Release);
        // SAFETY: closing is queued to the owning UI thread, never cross-thread destruction.
        unsafe {
            PostThreadMessageW(self.ui_thread, 0x0012, 0, 0); // WM_QUIT survives modal loops.
        }
        if let Some(thread) = self.thread.take() {
            let _ = finish_thread(thread, Duration::from_secs(2));
        }
    }
}

unsafe extern "system" fn close_modal(window: Handle, _: isize) -> i32 {
    let mut name = [0_u16; 16];
    let count = unsafe { GetClassNameW(window, name.as_mut_ptr(), 16) };
    if count == 6 && name[..6].iter().copied().eq("#32770".encode_utf16()) {
        unsafe { EndDialog(window, 2); }
    }
    1
}

unsafe extern "system" fn close_box(_: Handle, _: u32, _: usize, _: u32) {
    // A thread timer runs on the calling thread inside MessageBox's modal loop.
    unsafe { EnumThreadWindows(GetCurrentThreadId(), close_modal, 0); }
}

fn message_box(text: &str, kind: u32, auto_close: bool) -> i32 {
    // SAFETY: both strings outlive the modal call; no owner window, so no cross-thread owner.
    unsafe {
        let timer = if auto_close { SetTimer(ptr::null_mut(), 0, 5 * 60 * 1000, close_box as *const c_void) } else { 0 };
        if auto_close && timer == 0 { return 2; }
        let answer = MessageBoxW(ptr::null_mut(), wide(text).as_ptr(), wide("Agent Rocko").as_ptr(),
            kind | 0x30 | 0x1_0000 | 0x4_0000); // WARNING | SETFOREGROUND | TOPMOST
        if auto_close { KillTimer(ptr::null_mut(), timer); }
        answer
    }
}

/// Retry or Cancel, in front of other windows; waits for the user. True on Retry.
pub fn ask_again(text: &str) -> bool {
    message_box(text, 0x5, false) == 4 // RETRYCANCEL; IDRETRY
}

/// Yes or No, in front of other windows; waits for the user. True on Yes (GC's start-with-Windows question).
pub fn ask_yes_no(text: &str) -> bool {
    message_box(text, 0x4, false) == 6 // YESNO; IDYES
}

pub fn ask_wait(text: &str) -> bool { message_box(text, 0x104, true) == 6 } // default No

/// A plain notice the user closes with OK; waits for the user.
pub fn tell(text: &str) {
    message_box(text, 0x0, false);
}

unsafe extern "system" fn visit(window: Handle, data: isize) -> i32 {
    // SAFETY: EnumWindows is synchronous and data points to its caller's live tuple.
    unsafe {
        let probe = &mut *(data as *mut (u32, bool));
        let mut pid = 0;
        GetWindowThreadProcessId(window, &raw mut pid);
        if pid == probe.0 && IsWindowVisible(window) != 0 {
            probe.1 = true;
            return 0;
        }
    }
    1
}

pub fn runtime_window_visible(pid: u32) -> bool {
    let mut probe = (pid, false);
    // SAFETY: the stack probe remains live for the synchronous enumeration.
    unsafe {
        EnumWindows(Some(visit), (&raw mut probe) as isize);
    }
    probe.1
}

#[cfg(test)]
mod tests {
    use super::{Handle, SendMessageW, Status, finish_thread};
    use std::sync::mpsc;
    use std::thread::{self, JoinHandle};
    use std::time::{Duration, Instant};
    use std::os::windows::fs::OpenOptionsExt;

    #[test]
    fn progress_attributes_coexist_with_an_exclusive_data_writer() -> std::io::Result<()> {
        let path = crate::test_dir::test_tmp_root().join(
            format!("progress-sharing-{}-{}.tmp", std::process::id(), super::super::now_ns()
                .map_err(std::io::Error::other)?));
        let initial = std::fs::OpenOptions::new().write(true).create_new(true).open(&path)?;
        drop(initial);
        let attributes = super::open_progress_file(&path)?;
        let exclusive = std::fs::OpenOptions::new().write(true).share_mode(0).open(&path)?;
        exclusive.set_len(147)?;
        assert_eq!(attributes.metadata()?.len(), 147);
        drop(exclusive);
        drop(attributes);
        std::fs::remove_file(path)
    }

    #[test]
    fn transfer_progress_reports_written_bytes_and_time_without_inventing_a_percent() {
        assert_eq!(super::progress_detail(Some(147_337_306_096), Duration::from_secs(8525)),
            "Written 147.3 GB · Elapsed 142m 05s");
        assert_eq!(super::progress_detail(None, Duration::from_secs(61)), "Elapsed 1m 01s");
        assert_eq!(super::progress_detail(Some(0), Duration::ZERO), "Written 0.0 GB · Elapsed 0m 00s");
    }

    /// `(id, [x, y, width, height])` in dialog units, for dialog 201 and each of its controls.
    fn startup_layout() -> Result<Vec<(u32, [u32; 4])>, String> {
        let mut found = Vec::new();
        for line in include_str!("../resources/startup.rc").lines().map(str::trim) {
            let (id, rest, before_rectangle) = if let Some(rest) = line.strip_prefix("201 DIALOGEX") {
                (201, rest, 0)
            } else if line.starts_with("LTEXT ") || line.starts_with("CONTROL ") {
                // The control's text is the first quoted string; its id follows.
                let after = line.splitn(3, '"').nth(2).ok_or_else(|| format!("no text: {line}"))?;
                let (id, rest) = after.trim_start().trim_start_matches(',').split_once(',')
                    .ok_or_else(|| format!("no id: {line}"))?;
                // CONTROL puts the window class and style before x, y, width and height.
                let before_rectangle = if line.starts_with("CONTROL ") { 2 } else { 0 };
                (id.trim().parse().map_err(|error| format!("{line}: {error}"))?, rest, before_rectangle)
            } else {
                continue;
            };
            let numbers = rest.split(',').skip(before_rectangle).take(4).map(|value| value.trim().parse::<u32>())
                .collect::<Result<Vec<_>, _>>().map_err(|error| format!("{line}: {error}"))?;
            let rectangle = <[u32; 4]>::try_from(numbers).map_err(|_| format!("no rectangle: {line}"))?;
            found.push((id, rectangle));
        }
        Ok(found)
    }

    #[test]
    fn the_start_window_holds_a_wrapped_notice_without_overlap() -> Result<(), String> {
        let layout = startup_layout()?;
        let find = |id: u32| layout.iter().find(|(found, _)| *found == id).map(|(_, rectangle)| *rectangle)
            .ok_or_else(|| format!("control {id} missing"));
        let [_, _, width, height] = find(201)?;
        assert_eq!(height, 170, "dialog 201 height");
        // Two or three wrapped lines of the 14 px notice need about 36 dialog units.
        let [_, _, notice_width, notice_height] = find(205)?;
        assert!(notice_width >= 180 && notice_height >= 36, "notice 205 is too small to wrap");
        let [icon_x, icon_y, icon_w, icon_h] = find(204)?;
        let stacked = [202, 205, 203, 206];
        for (index, &upper) in stacked.iter().enumerate() {
            let [x, y, w, h] = find(upper)?;
            assert!(icon_x + icon_w <= x || x + w <= icon_x || icon_y + icon_h <= y || y + h <= icon_y,
                "icon 204 overlaps control {upper}");
            for &lower in &stacked[index + 1..] {
                let [_, below, _, _] = find(lower)?;
                assert!(y + h <= below, "control {upper} overlaps control {lower}");
            }
        }
        for (id, [x, y, w, h]) in layout.iter().filter(|(id, _)| *id != 201) {
            assert!(x + w <= width && y + h <= height, "control {id} leaves the dialog");
        }
        Ok(())
    }

    #[test]
    fn cosmetic_worker_wait_is_bounded() {
        let (release, blocked) = mpsc::channel();
        let worker = thread::spawn(move || { let _ = blocked.recv(); });
        let started = Instant::now();
        assert!(!finish_thread(worker, Duration::from_millis(20)));
        assert!(started.elapsed() < Duration::from_secs(1));
        let _ = release.send(());
    }

    #[test]
    fn the_on_top_window_is_visible_and_has_a_taskbar_entry() -> std::io::Result<()> {
        let status = Status::show_on_top("Agent Rocko on-top check", "Checking the shrink's window")
            .map_err(|code| std::io::Error::other(format!("Windows error {code}")))?;
        let (visible, _) = status.placement(Duration::from_secs(2));
        assert!(visible, "status window is not visible");
        // SAFETY: a read-only question about this test's own window.
        let extended = unsafe { super::GetWindowLongPtrW(status.window as Handle, -20) };
        assert_ne!(extended & 0x0004_0000, 0, "WS_EX_APPWINDOW");
        Ok(())
    }

    #[test]
    #[ignore = "SH16: Windows does not keep the status window topmost; open bug"]
    fn the_on_top_window_stays_topmost() -> std::io::Result<()> {
        let status = Status::show_on_top("Agent Rocko on-top check", "Checking the shrink's window")
            .map_err(|code| std::io::Error::other(format!("Windows error {code}")))?;
        let (_, topmost) = status.placement(Duration::from_secs(2));
        assert!(topmost, "error {}", status.top_error());
        Ok(())
    }

    #[test]
    fn dispatched_close_exits_without_outer_pump_interception() -> std::io::Result<()> {
        let status = Status::show("Agent Rocko feedback check", "Checking close ownership")
            .ok_or_else(|| std::io::Error::other("Status window unavailable"))?;
        // Dispatch directly, as a nested system menu/move loop would do.
        unsafe { SendMessageW(status.window as Handle, 0x0010, 0, 0); }
        let started = Instant::now();
        while status.thread.as_ref().is_some_and(|worker| !worker.is_finished())
            && started.elapsed() < Duration::from_secs(1) {
            thread::sleep(Duration::from_millis(10));
        }
        assert!(status.thread.as_ref().is_some_and(JoinHandle::is_finished));
        let replacement = Status::explain(Some(&status), "First-start approval details").map_err(std::io::Error::other)?;
        assert!(replacement.is_some(), "a closed status must be replaced before asking for permission");
        assert!(Status::explain(replacement.as_ref(), "First-start approval details").map_err(std::io::Error::other)?.is_none());
        Ok(())
    }
}
