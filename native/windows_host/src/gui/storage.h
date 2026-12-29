#ifndef AR_HOST_STORAGE_H
#define AR_HOST_STORAGE_H
#include "webview.h"
#ifdef __cplusplus
extern "C" {
#endif
/* Windows-only. Attach/detach on the WebView UI thread. */
void *ar_storage_bind(webview_t view, int application_port);
void ar_storage_unbind(void *binding);
int ar_webview_is_local_source(webview_t view, int app_port, int bridge_port);
void *ar_navigation_guard_attach(webview_t view, int app_port, int bridge_port);
void ar_navigation_guard_detach(void *guard);
#ifdef __cplusplus
}
#endif
#endif
