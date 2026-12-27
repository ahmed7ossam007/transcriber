(function () {
  'use strict';

  var drop = document.getElementById('drop');
  var input = document.getElementById('file');
  var dropPanel = document.getElementById('dropPanel');
  var jobPanel = document.getElementById('jobPanel');
  var jobName = document.getElementById('jobName');
  var jobState = document.getElementById('jobState');
  var jobError = document.getElementById('jobError');
  var bar = document.getElementById('bar');
  var barFill = document.getElementById('barFill');
  var resultPanel = document.getElementById('resultPanel');
  var resultMeta = document.getElementById('resultMeta');
  var downloads = document.getElementById('downloads');
  var viewText = document.getElementById('viewText');
  var viewCues = document.getElementById('viewCues');
  var viewSrt = document.getElementById('viewSrt');
  var reset = document.getElementById('reset');
  var resetResult = document.getElementById('resetResult');

  var pollTimer = null;
  var currentJob = null;

  function setProgress(fraction) {
    var percent = Math.max(0, Math.min(100, Math.round(fraction * 100)));
    barFill.style.width = percent + '%';
    bar.setAttribute('aria-valuenow', String(percent));
  }

  function fail(message) {
    jobError.textContent = message;
    jobError.hidden = false;
    jobState.textContent = 'Stopped';
    if (pollTimer) {
      clearTimeout(pollTimer);
      pollTimer = null;
    }
  }

  function resetView() {
    if (pollTimer) clearTimeout(pollTimer);
    pollTimer = null;
    currentJob = null;
    input.value = '';
    dropPanel.hidden = false;
    jobPanel.hidden = true;
    resultPanel.hidden = true;
    jobError.hidden = true;
    setProgress(0);
  }

  function humanSize(bytes) {
    if (bytes > 1024 * 1024) return (bytes / (1024 * 1024)).toFixed(1) + ' MB';
    return Math.max(1, Math.round(bytes / 1024)) + ' KB';
  }

  function upload(file) {
    resetView();
    dropPanel.hidden = true;
    jobPanel.hidden = false;
    jobName.textContent = file.name + ' · ' + humanSize(file.size);
    jobState.textContent = 'Uploading';
    setProgress(0.02);

    var request = new XMLHttpRequest();
    request.open('POST', '/api/jobs');
    request.setRequestHeader('X-Filename', encodeURIComponent(file.name));
    request.setRequestHeader('Content-Type', 'application/octet-stream');

    request.upload.addEventListener('progress', function (event) {
      if (event.lengthComputable) setProgress(0.02 + (event.loaded / event.total) * 0.08);
    });

    request.addEventListener('load', function () {
      var payload = {};
      try { payload = JSON.parse(request.responseText); } catch (error) { payload = {}; }
      if (request.status !== 201 || !payload.id) {
        fail(payload.error || 'The server rejected that file.');
        return;
      }
      currentJob = payload.id;
      jobState.textContent = 'Queued';
      poll();
    });

    request.addEventListener('error', function () {
      fail('Could not reach the local server. Is it still running?');
    });

    request.send(file);
  }

  function poll() {
    if (!currentJob) return;
    fetch('/api/jobs/' + currentJob)
      .then(function (response) { return response.json(); })
      .then(function (job) {
        if (job.state === 'error') {
          fail(job.error || 'Transcription failed.');
          return;
        }
        setProgress(job.state === 'done' ? 1 : Math.max(0.1, job.progress));
        if (job.state === 'done') {
          jobState.textContent = 'Done';
          show(job);
          return;
        }
        jobState.textContent = job.state === 'working' ? 'Transcribing' : 'Queued';
        pollTimer = setTimeout(poll, 500);
      })
      .catch(function () {
        fail('Lost contact with the local server.');
      });
  }

  function show(job) {
    jobPanel.hidden = true;
    resultPanel.hidden = false;

    var meta = job.meta || {};
    resultMeta.innerHTML = '';
    [job.filename, meta.duration, meta.words ? meta.words + ' words' : '', meta.model]
      .filter(Boolean)
      .forEach(function (value) {
        var span = document.createElement('span');
        span.textContent = value;
        resultMeta.appendChild(span);
      });

    downloads.innerHTML = '';
    ['txt', 'srt', 'md', 'json'].forEach(function (kind) {
      var link = document.createElement('a');
      link.href = '/api/jobs/' + job.id + '/' + kind;
      link.textContent = kind;
      link.setAttribute('download', '');
      downloads.appendChild(link);
    });

    fetch('/api/jobs/' + job.id + '/json')
      .then(function (response) { return response.json(); })
      .then(function (data) {
        renderText(data.paragraphs || []);
        renderCues(data.cues || []);
        viewSrt.textContent = srtFrom(data.cues || []);
      });
  }

  function renderText(paragraphs) {
    viewText.innerHTML = '';
    paragraphs.forEach(function (block) {
      var paragraph = document.createElement('p');
      paragraph.textContent = block;
      viewText.appendChild(paragraph);
    });
  }

  function renderCues(cues) {
    viewCues.innerHTML = '';
    cues.forEach(function (cue) {
      var row = document.createElement('div');
      row.className = 'cue';
      var time = document.createElement('time');
      time.textContent = clock(cue.start);
      var text = document.createElement('span');
      text.textContent = cue.text;
      row.appendChild(time);
      row.appendChild(text);
      viewCues.appendChild(row);
    });
  }

  function clock(seconds) {
    var total = Math.floor(seconds);
    var minutes = Math.floor(total / 60);
    var rest = total % 60;
    return (minutes < 10 ? '0' : '') + minutes + ':' + (rest < 10 ? '0' : '') + rest;
  }

  function srtTime(seconds) {
    var millis = Math.round(seconds * 1000);
    var hours = Math.floor(millis / 3600000);
    millis -= hours * 3600000;
    var minutes = Math.floor(millis / 60000);
    millis -= minutes * 60000;
    var secs = Math.floor(millis / 1000);
    millis -= secs * 1000;
    function pad(value, width) {
      return String(value).padStart(width, '0');
    }
    return pad(hours, 2) + ':' + pad(minutes, 2) + ':' + pad(secs, 2) + ',' + pad(millis, 3);
  }

  function srtFrom(cues) {
    return cues.map(function (cue, index) {
      return (index + 1) + '\n' + srtTime(cue.start) + ' --> ' + srtTime(cue.end) + '\n' + cue.text + '\n';
    }).join('\n');
  }

  document.querySelectorAll('.tab').forEach(function (tab) {
    tab.addEventListener('click', function () {
      document.querySelectorAll('.tab').forEach(function (other) {
        other.classList.toggle('is-active', other === tab);
        other.setAttribute('aria-selected', other === tab ? 'true' : 'false');
      });
      var wanted = tab.getAttribute('data-view');
      viewText.hidden = wanted !== 'text';
      viewCues.hidden = wanted !== 'cues';
      viewSrt.hidden = wanted !== 'srt';
    });
  });

  ['dragenter', 'dragover'].forEach(function (name) {
    drop.addEventListener(name, function (event) {
      event.preventDefault();
      drop.classList.add('is-over');
    });
  });

  ['dragleave', 'drop'].forEach(function (name) {
    drop.addEventListener(name, function (event) {
      event.preventDefault();
      drop.classList.remove('is-over');
    });
  });

  drop.addEventListener('drop', function (event) {
    var file = event.dataTransfer && event.dataTransfer.files && event.dataTransfer.files[0];
    if (file) upload(file);
  });

  input.addEventListener('change', function () {
    if (input.files && input.files[0]) upload(input.files[0]);
  });

  reset.addEventListener('click', resetView);
  resetResult.addEventListener('click', resetView);
})();
