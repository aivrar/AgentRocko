/* Cache-only native maintenance. No filesystem traversal or profile deletion.
 * Uses the stable WebView2/CDP API already present in our SDK. */
#include "storage.h"
#include <windows.h>
#include <WebView2.h>
#include <wrl.h>
#include <cstring>
#include <cwchar>
#include <memory>
#include <string>

using Microsoft::WRL::Callback;
using Microsoft::WRL::ComPtr;

namespace {
struct Binding {
    webview_t view;
    int port;
    bool busy = false;
};
using Owner = std::shared_ptr<Binding>;

bool is_loopback_origin_url(const std::wstring &url, int port) {
    if (port < 1 || port > 65535) return false;
    const std::wstring port_str = L":" + std::to_wstring(port);
    const std::wstring prefixes[2] = {
        L"http://127.0.0.1" + port_str,
        L"http://localhost" + port_str,
    };
    for (const auto &prefix : prefixes) {
        if (url.rfind(prefix, 0) == 0) {
            if (url.size() == prefix.size()) return true;
            wchar_t next = url[prefix.size()];
            if (next == L'/' || next == L'?' || next == L'#') return true;
        }
    }
    return false;
}

bool local_source(ICoreWebView2 *core, int port) {
    LPWSTR source = nullptr;
    if (FAILED(core->get_Source(&source)) || !source) return false;
    const std::wstring url(source);
    CoTaskMemFree(source);
    return is_loopback_origin_url(url, port);
}

struct NavGuard {
    ComPtr<ICoreWebView2> core;
    EventRegistrationToken nav_token{};
    EventRegistrationToken new_win_token{};
    bool has_nav_token = false;
    bool has_new_win_token = false;
    int app_port = 0;
    int bridge_port = 0;
    bool navigated_to_app = false;
};

void request(const char *sequence, const char *arguments, void *argument) {
    auto state = *static_cast<Owner *>(argument);
    const auto fail = [&]() {
        webview_return(state->view, sequence, 1, "\"Browser cache maintenance is unavailable or already running.\"");
    };
    try {
        const bool preview = arguments && std::strcmp(arguments, "[\"preview\"]") == 0;
        const bool clear = arguments && std::strcmp(arguments, "[\"clear-disk-cache\"]") == 0;
        auto controller = static_cast<ICoreWebView2Controller *>(webview_get_native_handle(
            state->view, WEBVIEW_NATIVE_HANDLE_KIND_BROWSER_CONTROLLER));
        ComPtr<ICoreWebView2> core;
        if ((!preview && !clear) || !controller || FAILED(controller->get_CoreWebView2(&core)) ||
            !local_source(core.Get(), state->port)) { fail(); return; }
        if (preview) {
            webview_return(state->view, sequence, 0, state->busy
                ? "{\"category\":\"webview-cache\",\"busy\":true,\"mutates\":false,\"reclaimable_bytes\":null,\"preserves_site_data\":true}"
                : "{\"category\":\"webview-cache\",\"busy\":false,\"mutates\":false,\"reclaimable_bytes\":null,\"preserves_site_data\":true}");
            return;
        }
        if (state->busy) { fail(); return; }
        const std::string reply(sequence);
        const std::weak_ptr<Binding> weak(state);
        auto handler = Callback<ICoreWebView2CallDevToolsProtocolMethodCompletedHandler>(
            [weak, reply](HRESULT result, LPCWSTR) -> HRESULT {
                if (auto live = weak.lock()) {
                    live->busy = false;
                    webview_return(live->view, reply.c_str(), FAILED(result) ? 1 : 0, FAILED(result)
                        ? "\"WebView did not confirm cache cleanup.\""
                        : "{\"category\":\"webview-cache\",\"cleared\":true,\"freed_bytes\":null,\"preserves_site_data\":true}");
                }
                return S_OK;
            });
        state->busy = true;
        const HRESULT result = core->CallDevToolsProtocolMethod(L"Network.clearBrowserCache", L"{}", handler.Get());
        if (FAILED(result)) { state->busy = false; fail(); }
    } catch (...) { state->busy = false; fail(); }
}
}

extern "C" void *ar_storage_bind(webview_t view, int application_port) {
    if (!view || application_port < 1 || application_port > 65535) return nullptr;
    try {
        auto owner = std::make_unique<Owner>(std::make_shared<Binding>(Binding{view, application_port, false}));
        if (webview_bind(view, "appStorage", request, owner.get()) != WEBVIEW_ERROR_OK) return nullptr;
        return owner.release();
    } catch (...) { return nullptr; }
}

extern "C" void ar_storage_unbind(void *binding) {
    auto owner = static_cast<Owner *>(binding);
    if (!owner) return;
    webview_unbind((*owner)->view, "appStorage");
    delete owner; // Outstanding callbacks hold only weak references.
}

extern "C" int ar_webview_is_local_source(webview_t view, int app_port, int bridge_port) {
    if (!view) return 0;
    try {
        auto controller = static_cast<ICoreWebView2Controller *>(webview_get_native_handle(
            view, WEBVIEW_NATIVE_HANDLE_KIND_BROWSER_CONTROLLER));
        ComPtr<ICoreWebView2> core;
        if (!controller || FAILED(controller->get_CoreWebView2(&core)) || !core) return 0;
        LPWSTR source = nullptr;
        if (FAILED(core->get_Source(&source)) || !source) return 0;
        const std::wstring url(source);
        CoTaskMemFree(source);
        if (is_loopback_origin_url(url, app_port)) return 1;
        if (bridge_port > 0 && is_loopback_origin_url(url, bridge_port)) return 1;
        return 0;
    } catch (...) {
        return 0;
    }
}

extern "C" void *ar_navigation_guard_attach(webview_t view, int app_port, int bridge_port) {
    if (!view) return nullptr;
    try {
        auto controller = static_cast<ICoreWebView2Controller *>(webview_get_native_handle(
            view, WEBVIEW_NATIVE_HANDLE_KIND_BROWSER_CONTROLLER));
        ComPtr<ICoreWebView2> core;
        if (!controller || FAILED(controller->get_CoreWebView2(&core)) || !core) return nullptr;
        auto guard = std::make_shared<NavGuard>();
        guard->core = core;
        guard->app_port = app_port;
        guard->bridge_port = bridge_port;
        std::weak_ptr<NavGuard> weak_nav(guard);
        auto nav_handler = Callback<ICoreWebView2NavigationStartingEventHandler>(
            [weak_nav](ICoreWebView2 *, ICoreWebView2NavigationStartingEventArgs *args) -> HRESULT {
                auto live = weak_nav.lock();
                if (!live || !args) return S_OK;
                LPWSTR uri_raw = nullptr;
                if (FAILED(args->get_Uri(&uri_raw)) || !uri_raw) {
                    args->put_Cancel(TRUE);
                    return S_OK;
                }
                std::wstring uri(uri_raw);
                CoTaskMemFree(uri_raw);
                bool allowed_app = is_loopback_origin_url(uri, live->app_port) ||
                    (live->bridge_port > 0 && is_loopback_origin_url(uri, live->bridge_port));
                if (allowed_app) {
                    live->navigated_to_app = true;
                    return S_OK;
                }
                if (!live->navigated_to_app &&
                    (uri == L"about:blank" || uri.rfind(L"data:", 0) == 0)) {
                    return S_OK;
                }
                args->put_Cancel(TRUE);
                return S_OK;
            });
        if (SUCCEEDED(core->add_NavigationStarting(nav_handler.Get(), &guard->nav_token))) {
            guard->has_nav_token = true;
        }
        std::weak_ptr<NavGuard> weak_win(guard);
        auto new_win_handler = Callback<ICoreWebView2NewWindowRequestedEventHandler>(
            [weak_win](ICoreWebView2 *, ICoreWebView2NewWindowRequestedEventArgs *args) -> HRESULT {
                auto live = weak_win.lock();
                if (!live || !args) return S_OK;
                LPWSTR uri_raw = nullptr;
                bool allowed = false;
                if (SUCCEEDED(args->get_Uri(&uri_raw)) && uri_raw) {
                    std::wstring uri(uri_raw);
                    CoTaskMemFree(uri_raw);
                    allowed = is_loopback_origin_url(uri, live->app_port) ||
                        (live->bridge_port > 0 && is_loopback_origin_url(uri, live->bridge_port));
                }
                if (!allowed) {
                    args->put_Handled(TRUE);
                }
                return S_OK;
            });
        if (SUCCEEDED(core->add_NewWindowRequested(new_win_handler.Get(), &guard->new_win_token))) {
            guard->has_new_win_token = true;
        }
        auto owner = std::make_unique<std::shared_ptr<NavGuard>>(std::move(guard));
        return owner.release();
    } catch (...) {
        return nullptr;
    }
}

extern "C" void ar_navigation_guard_detach(void *guard_ptr) {
    auto owner = static_cast<std::shared_ptr<NavGuard> *>(guard_ptr);
    if (!owner) return;
    if (*owner && (*owner)->core) {
        if ((*owner)->has_nav_token) {
            (*owner)->core->remove_NavigationStarting((*owner)->nav_token);
            (*owner)->has_nav_token = false;
        }
        if ((*owner)->has_new_win_token) {
            (*owner)->core->remove_NewWindowRequested((*owner)->new_win_token);
            (*owner)->has_new_win_token = false;
        }
    }
    delete owner;
}
