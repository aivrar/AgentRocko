# C863 ? reconcile worker lifecycle failures without retrying effects

Start/load/unload/stop failures now perform one existing catalog/schema refresh. The original worker diagnostic stays visible through that read. A failed catalog remains a read error, never verified absence. No lifecycle effect is repeated. Successful effects use the same existing refresh.

54 UI cases pass on final code. The load feedback case now checks a real renderer interaction: a ready worker's failed load is reconciled to the returned degraded state, one additional catalog read, original failure retained, no loading indicator left. Other creative workspace tests cover the existing catalog boundaries. No backend permissions, policy, catalog versions or installed app changed. Browser qualification after the normal source restart remains pending.

