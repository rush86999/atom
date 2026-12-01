Concrete defect: stale source-load state. If `agentId`/`jobId` changes while `loadSources` is awaiting `requestHeaders` or its fetch, `isCurrent()` becomes false, so its `finally` skips `setSourceLoading(false)`. The job-change effect resets job/answer but not source state. The new job inherits `sourceLoading=true`; `loadSources` early-returns and the source button stays disabled. It also leaves the previous job’s source list visible. This is a mounted job-switch leak, not an unmount-only concern. The answer POST’s duplicate guard is separately set before the auth await, so this diff does not touch it.

```diff
@@
     setAnswer("");
     setError(null);
     setNotice(null);
+    setSources([]);
+    setSourceKey("");
+    setSourceLoading(false);
+    setSourceError(null);
+    setSourcePickerOpen(false);
     setSubmitting(false);
     submittingRef.current = false;
     setLoading(Boolean(agentId && jobId));
```
