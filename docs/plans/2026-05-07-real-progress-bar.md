# Real Upload Progress Implementation Plan

> **For Antigravity:** REQUIRED SUB-SKILL: Load executing-plans to implement this plan task-by-task.

**Goal:** Implement real-time upload progress tracking using XMLHttpRequest and fix the backend to stream large files to disk instead of buffering in memory.

**Architecture:** Switch frontend upload from `fetch` to `XMLHttpRequest` to capture `upload.onprogress`. On the backend, use `shutil.copyfileobj(file.file, f)` to stream the FastAPI `UploadFile` to disk, preventing RAM exhaustion.

**Tech Stack:** JavaScript (Vanilla, XHR), Python (FastAPI)

---

### Task 1: Fix Backend File Streaming

**Files:**
- Modify: `app/main.py:72-74`

**Step 1: Write the minimal implementation**

```python
    # Remove these lines:
    # content = await file.read()
    # with open(upload_path, "wb") as f:
    #     f.write(content)

    # Replace with:
    with open(upload_path, "wb") as f:
        shutil.copyfileobj(file.file, f)
```

**Step 2: Commit**

```bash
git add app/main.py
git commit -m "fix: stream uploaded files to disk to save RAM"
```

### Task 2: Implement Real Frontend Progress Bar

**Files:**
- Modify: `app/static/index.html:413-448`

**Step 1: Write the minimal implementation**

```javascript
// Replace the entire uploadFile function with this XHR implementation:
function uploadFile(file) {
  zone.classList.add('uploading');
  bar.style.width = '0%';

  const fd = new FormData();
  fd.append('file', file);

  const xhr = new XMLHttpRequest();
  xhr.open('POST', '/api/maps', true);

  xhr.upload.onprogress = (e) => {
    if (e.lengthComputable) {
      const pct = Math.round((e.loaded / e.total) * 100);
      bar.style.width = pct + '%';
    }
  };

  xhr.onload = () => {
    if (xhr.status >= 200 && xhr.status < 300) {
      bar.style.width = '100%';
      toast('✓ Uploaded — processing tiles…');
      loadMaps();
      startPolling();
    } else {
      let errStr = 'Upload failed';
      try { errStr = JSON.parse(xhr.responseText).detail || errStr; } catch(e){}
      toast('✗ ' + errStr, true);
    }
    resetZone();
  };

  xhr.onerror = () => {
    toast('✗ Network error during upload', true);
    resetZone();
  };

  function resetZone() {
    setTimeout(() => {
      zone.classList.remove('uploading');
      bar.style.width = '0';
    }, 600);
    fileInput.value = '';
  }

  xhr.send(fd);
}
```

**Step 2: Commit**

```bash
git add app/static/index.html
git commit -m "feat: use XHR for real upload progress"
```
