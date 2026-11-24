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

bool local_source(ICoreWebView2 *core, int port) {
    LPWSTR source = nullptr;
    if (FAILED(core->get_Source(&source)) || !source) return false;
    const std::wstring url(source);
    CoTaskMemFree(source);
    const auto suffix = L":" + std::to_wstring(port) + L"/";
    return url.rfind(L"http://localhost" + suffix, 0) == 0 ||
           url.rfind(L"http://127.0.0.1" + suffix, 0) == 0;
}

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
