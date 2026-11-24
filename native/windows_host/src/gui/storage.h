#ifndef AR_HOST_STORAGE_H
#define AR_HOST_STORAGE_H
#include "webview.h"
#ifdef __cplusplus
extern "C" {
#endif
/* Windows-only. Attach/detach on the WebView UI thread. */
void *ar_storage_bind(webview_t view, int application_port);
void ar_storage_unbind(void *binding);
#ifdef __cplusplus
}
#endif
#endif
