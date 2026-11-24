# C524: plain continuation resumed production, then hit a timing-check bug

The normal source UI Full auto prompt was only ?Continue and finish the saved production.? Sol made8 observed calls and9 successful tool calls, including one host-approved resume with retry_failed=true. It reused all saved media, refreshed review to project revision9 and did no edits or render. Production revision28 awaits review.

The background checkpoint deferred four times while the foreground session was busy, then ran and delivered its own response without a further user prompt. It attempted approval, which was refused by the timing guard. The response honestly said unfinished. This qualifies background delivery, not finished production.

The timing guard compares narration only with the original visual clip. That clip is now the first of four short pieces per scene. All12 pieces really cover10.956 seconds, but the guard ignores the repeats and reports three false overruns. Approval is safely blocked, but normal completion is impossible until that structural check recognizes contiguous scene coverage. C525 addresses it without changing media/timing or authorizations.

No build, install, activation, download, new generation or manual project edit occurred. Original failed render remains retained. AR-C05 final render/playback is open.
