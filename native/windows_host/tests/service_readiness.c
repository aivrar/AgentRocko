#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "bridge/service.h"
#include "bridge/http_bridge.h"
static int http_status, http_ok, port_up, process_up, failures;
static int spawn_count, execute_count, http_count;
static const char *interleave_command;
static void (*interleave)(void);
static service_manager_t *race_manager;
static int race_index, restart_during_stop, overlapping_stop;
const char *linux_error_string(linux_error_t e) { (void)e; return "fixture"; }
linux_error_t http_get(const char *url, http_response_t *r) {
 (void)url; ++http_count; memset(r, 0, sizeof(*r)); r->status_code = http_status;
 return http_ok ? LINUX_OK : LINUX_ERR_NOT_AVAILABLE;
}
#ifdef _WIN32
linux_error_t http_probe_status(const char *url, http_response_t *r) {
 return http_get(url, r);
}
#endif
void http_response_free(http_response_t *r) { free(r->body); memset(r, 0, sizeof(*r)); }
static linux_error_t execute(linux_backend_t *b, const char *cmd, char **out, char **err, int *code) {
 (void)b; if(err) *err=NULL; if(code) *code=0;
 ++execute_count;
 if (strstr(cmd,"nohup ")) ++spawn_count;
 const char *value = strstr(cmd,"nohup ") ? "42" :
     strstr(cmd,"/dev/tcp/") ? (port_up ? "UP" : "DOWN") : (process_up ? "UP" : "DOWN");
 if (interleave && strstr(cmd, interleave_command)) {
  void (*callback)(void) = interleave;
  interleave = NULL;
  callback();
 }
 if(out) *out=strdup(value);
 return LINUX_OK;
}
static void check(const char *name, int actual, int expected) {
 printf("{\"case\":\"%s\",\"actual\":%d,\"expected\":%d}\n",name,actual,expected);
 failures += actual != expected;
}
static void stop_during_probe(void) { svc_stop(race_manager, race_index); }
static void restart_during_probe(void) {
 svc_stop(race_manager, race_index);
 svc_start(race_manager, race_index); /* The fixture deliberately reuses PID42. */
}
static void start_during_stop(void) {
 restart_during_stop = svc_start(race_manager, race_index);
 overlapping_stop = svc_stop(race_manager, race_index);
}
int main(int argc, char **argv) {
 linux_backend_t backend={0}; backend.exec=execute;
 service_manager_t manager;svc_init(&manager,&backend);
 if (argc > 1 && strcmp(argv[1], "status") == 0) {
  int status_index=svc_register(&manager,"status","fixture",NULL,0);
  memset(manager.services[status_index].error, 1, sizeof(manager.services[status_index].error)-1);
  char *status=svc_status_json(&manager);
  if (!status) return 1;
  puts(status);
  int complete = strlen(status)>1530 && strcmp(status+strlen(status)-3,"\"}]")==0;
  free(status);
  COMPAT_MUTEX_DESTROY(manager.lock);
  return complete ? 0 : 1;
 }
 int i=svc_register(&manager,"app","fixture","http://localhost:10190/",10190);
 check("repeat_registration_reuses_owned_service",svc_register(&manager,"app","fixture","http://localhost:10190/",10190),i);
 check("conflicting_registration_rejected",svc_register(&manager,"app","different","http://localhost:10190/",10190),-1);
 check("registration_did_not_duplicate_slots",manager.count,1);
 process_up=1;
 svc_start(&manager,i);check("spawn_is_not_http_readiness",manager.services[i].state,SVC_STARTING);
 check("alive_process_http_unavailable",svc_check(&manager,i),SVC_STARTING);
 port_up=1;check("linux_port_not_host_http",svc_check(&manager,i),SVC_STARTING);
 http_ok=1;http_status=503;check("http_loading",svc_check(&manager,i),SVC_STARTING);
 http_status=500;check("http_failure",svc_check(&manager,i),SVC_STARTING);
 http_status=200;check("http_ready",svc_check(&manager,i),SVC_RUNNING);
 http_ok=0;port_up=0;process_up=0;check("dead_process",svc_check(&manager,i),SVC_FAILED);
 http_ok=1;http_status=200;
 check("http_recovers_after_failed_observation",svc_check(&manager,i),SVC_RUNNING);
 int j=svc_register(&manager,"port","fixture",NULL,10191);process_up=1;port_up=0;
 svc_start(&manager,j);check("port_service_starting",manager.services[j].state,SVC_STARTING);
 check("port_still_unavailable",svc_check(&manager,j),SVC_STARTING);
 port_up=1;check("port_ready",svc_check(&manager,j),SVC_RUNNING);
 int k=svc_register(&manager,"headless","fixture",NULL,0);
 svc_start(&manager,k);check("headless_alive",svc_check(&manager,k),SVC_RUNNING);

 race_manager=&manager;race_index=j;
 int before=spawn_count;
 check("duplicate_start_rejected",svc_start(&manager,j),LINUX_ERR_ALREADY_RUNNING);
 check("duplicate_start_did_not_spawn",spawn_count,before);
 interleave_command="/dev/tcp/";interleave=stop_during_probe;
 check("late_port_result_cannot_undo_stop",svc_check(&manager,j),SVC_STOPPED);
 before=execute_count;
 check("repeated_stop_is_noop",svc_stop(&manager,j),LINUX_OK);
 check("repeated_stop_did_not_signal",execute_count,before);
 svc_start(&manager,j);
 interleave=restart_during_probe;
 check("late_port_result_cannot_overwrite_restart",svc_check(&manager,j),SVC_STARTING);
 check("restart_pid_can_be_reused",manager.services[j].pid,42);

 /* The process-liveness fallback also releases the lock during its query. */
 int h=svc_register(&manager,"http-race","fixture","http://127.0.0.1:10192/",10192);
 http_ok=0;process_up=1;svc_start(&manager,h);race_index=h;
 interleave_command="kill -0";interleave=stop_during_probe;
 check("late_process_result_cannot_undo_stop",svc_check(&manager,h),SVC_STOPPED);
 http_ok=1;http_status=200;before=http_count;
 check("healthy_endpoint_cannot_start_stopped_service",svc_check(&manager,h),SVC_STOPPED);
 check("stopped_service_does_not_probe",http_count,before);

 svc_start(&manager,h);before=spawn_count;
 interleave_command="sleep 2";interleave=start_during_stop;
 svc_stop(&manager,h);
 check("start_during_stop_rejected",restart_during_stop,LINUX_ERR_NOT_AVAILABLE);
 check("overlapping_stop_rejected",overlapping_stop,LINUX_ERR_NOT_AVAILABLE);
 check("start_during_stop_did_not_spawn",spawn_count,before);
 check("stopped_pid_cleared",manager.services[h].pid,0);
 check("stop_guard_released",manager.services[h].stopping,0);
 COMPAT_MUTEX_DESTROY(manager.lock);
 return failures ? 1 : 0;
}
