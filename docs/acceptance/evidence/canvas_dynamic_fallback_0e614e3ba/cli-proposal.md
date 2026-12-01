```diff
--- a/coordination.py
+++ b/coordination.py
@@
 def admit_coordination_plan(db, *, user_id, canvas_id, task, requested_targets,
-                            agent_ids, strategy="sequential", operation_id=None):
+                            agent_ids, strategy="sequential", operation_id=None,
+                            read_only=False):
@@
     result = _admit(db, user_id=str(user_id), canvas_id=str(canvas_id), task=task,
                     requested_targets=requested_targets, agent_ids=agent_ids,
-                    strategy=strategy, operation_id=identity)
+                    strategy=strategy, operation_id=identity, read_only=read_only)
@@
 def _admit(db, *, user_id, canvas_id, task, requested_targets, agent_ids,
-           strategy, operation_id):
+           strategy, operation_id, read_only=False):
@@
     if replay is not None:
         return replay
+    if read_only:
+        try:
+            record = (db.query(TaskOperationRecord)
+                      .filter(TaskOperationRecord.record_id == record_id)
+                      .populate_existing().one_or_none())
+        except Exception:
+            return decisions._effect_unknown(operation_id, canvas_id)
+        if record is None:
+            return decisions._refused("Coordination not found", http_status=404,
+                                      error_code="NOT_FOUND")
+        return decisions._committed_unverified(record)
     try:
```
