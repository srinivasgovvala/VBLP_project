(() => {
  "use strict";

  const fileInput = document.getElementById("recipient-file");
  const dropzone = document.getElementById("dropzone");
  const selectedFileRow = document.getElementById("selected-file-row");
  const selectedFileName = document.getElementById("selected-file-name");
  const uploadBtn = document.getElementById("upload-btn");
  const uploadFeedback = document.getElementById("upload-feedback");
  const recipientSummary = document.getElementById("recipient-summary");
  const statValidCount = document.getElementById("stat-valid-count");
  const statFormat = document.getElementById("stat-format");
  const statInvalidCount = document.getElementById("stat-invalid-count");
  const statSkippedCount = document.getElementById("stat-skipped-count");

  const presetSelect = document.getElementById("template-preset");
  const subjectInput = document.getElementById("email-subject");
  const messageInput = document.getElementById("email-message");
  const insertNameBtn = document.getElementById("insert-name-btn");
  const previewSubject = document.getElementById("preview-subject-text");
  const previewCardSubject = document.getElementById("preview-card-subject");
  const previewMessage = document.getElementById("preview-message-text");
  const includeUnsubscribe = document.getElementById("include-unsubscribe");
  const consentConfirmed = document.getElementById("consent-confirmed");
  const sendFeedback = document.getElementById("send-feedback");
  const sendBtn = document.getElementById("send-emails-btn");
  const campaignForm = document.getElementById("campaign-form");

  const progressSection = document.getElementById("progress-section");
  const progressStatus = document.getElementById("progress-status");
  const progressPercentLabel = document.getElementById("progress-percent-label");
  const progressBar = document.getElementById("campaign-progress-bar");
  const progTotal = document.getElementById("prog-total");
  const progProcessed = document.getElementById("prog-processed");
  const progAccepted = document.getElementById("prog-accepted");
  const progFailed = document.getElementById("prog-failed");
  const summaryBanner = document.getElementById("campaign-summary-banner");

  const presetsNode = document.getElementById("preset-templates-data");
  const presetTemplates = presetsNode ? JSON.parse(presetsNode.textContent || "[]") : [];
  const stepper1 = document.getElementById("stepper-1");
  const stepper2 = document.getElementById("stepper-2");
  const stepper3 = document.getElementById("stepper-3");

  function setActiveStep(stepNumber, isFinished = false) {
    const steps = [stepper1, stepper2, stepper3];
    steps.forEach((el, idx) => {
      if (!el) return;
      const num = idx + 1;
      el.classList.remove("is-active", "is-done");
      if (isFinished || num < stepNumber) {
        el.classList.add("is-done");
      } else if (num === stepNumber) {
        el.classList.add("is-active");
      }
    });
  }

  const state = {
    uploadId: null,
    idempotencyKey: null,
    validCount: 0,
    isUploading: false,
    isSending: false,
    dispatched: false,
    pollTimer: null,
  };

  function getCsrfToken() {
    const cookieMatch = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
    if (cookieMatch) {
      return decodeURIComponent(cookieMatch[1]);
    }
    const hiddenInput = campaignForm.querySelector("input[name='csrfmiddlewaretoken']");
    return hiddenInput ? hiddenInput.value : "";
  }

  function showAlert(el, kind, message) {
    el.hidden = false;
    el.className = `alert alert-${kind}`;
    el.textContent = message;
  }

  function hideAlert(el) {
    el.hidden = true;
    el.textContent = "";
  }

  function appendLineWithBoldName(parent, line, sampleName) {
    const parts = line.split(/\{\{\s*Name\s*\}\}/g);
    parts.forEach((part, idx) => {
      if (part) {
        parent.appendChild(document.createTextNode(part));
      }
      if (idx < parts.length - 1) {
        const strongEl = document.createElement("strong");
        strongEl.textContent = sampleName;
        parent.appendChild(strongEl);
      }
    });
  }

  function updatePreview() {
    const sampleName = "Srinivas";
    const rawSub = subjectInput.value.trim() || "Welcome to the VBLP Coding Round";
    const rawMsg =
      messageInput.value.trim() ||
      "Dear {{Name}},\n\nWelcome to the VBLP Coding Round! We are thrilled to have you participate and look forward to seeing your problem-solving skills in action.\n\nWe wish you the very best of luck!\n\nWarm regards,\nTeam VBLP";
    const replaceName = (text) => text.replace(/\{\{\s*Name\s*\}\}/g, sampleName);

    const renderedSub = replaceName(rawSub);
    previewSubject.textContent = renderedSub;
    if (previewCardSubject) {
      previewCardSubject.textContent = renderedSub;
    }

    previewMessage.innerHTML = "";
    const paragraphs = rawMsg.split(/\n\s*\n/).filter((p) => p.trim().length > 0);
    paragraphs.forEach((para) => {
      const pEl = document.createElement("p");
      const lines = para.split("\n");
      lines.forEach((line, idx) => {
        appendLineWithBoldName(pEl, line, sampleName);
        if (idx < lines.length - 1) {
          pEl.appendChild(document.createElement("br"));
        }
      });
      previewMessage.appendChild(pEl);
    });
  }

  function updateSendButtonState() {
    const ready =
      Boolean(state.uploadId) &&
      state.validCount > 0 &&
      !state.isUploading &&
      !state.isSending &&
      !state.dispatched &&
      subjectInput.value.trim().length > 0 &&
      messageInput.value.trim().length > 0 &&
      consentConfirmed.checked;

    sendBtn.disabled = !ready;
  }

  function resetUploadState() {
    state.uploadId = null;
    state.idempotencyKey = null;
    state.validCount = 0;
    state.dispatched = false;
    sendBtn.textContent = "SEND EMAILS";
    recipientSummary.hidden = true;
    setActiveStep(1);
    updateSendButtonState();
  }

  async function uploadSelectedFile() {
    const file = fileInput.files && fileInput.files[0];
    if (!file) {
      showAlert(uploadFeedback, "error", "Please choose a CSV, Excel, or TXT file first.");
      return;
    }

    state.isUploading = true;
    uploadBtn.disabled = true;
    uploadBtn.textContent = "Validating...";
    hideAlert(uploadFeedback);
    hideAlert(sendFeedback);

    const formData = new FormData();
    formData.append("file", file);

    try {
      const response = await fetch("/api/upload/", {
        method: "POST",
        headers: { "X-CSRFToken": getCsrfToken() },
        body: formData,
      });
      const data = await response.json();

      if (!response.ok || !data.ok) {
        resetUploadState();
        showAlert(uploadFeedback, "error", data.error || "Unable to validate uploaded file.");
        return;
      }

      state.uploadId = data.upload_id;
      state.idempotencyKey = data.idempotency_key;
      state.validCount = data.valid_count;
      state.dispatched = false;

      statValidCount.textContent = String(data.valid_count);
      statFormat.textContent = String(data.file_format || "-").toUpperCase();
      statInvalidCount.textContent = String(data.invalid_count || 0);
      statSkippedCount.textContent = String(
        (data.duplicate_count || 0) + (data.suppressed_count || 0)
      );
      recipientSummary.hidden = false;

      showAlert(
        uploadFeedback,
        "success",
        `${data.valid_count} valid recipient(s) loaded and staged. Click SEND EMAILS when your message is ready.`
      );
      setActiveStep(2);
    } catch (_err) {
      resetUploadState();
      showAlert(uploadFeedback, "error", "Network error while uploading the recipient file.");
    } finally {
      state.isUploading = false;
      uploadBtn.disabled = false;
      uploadBtn.textContent = "Validate & Load Recipients";
      updateSendButtonState();
    }
  }

  function renderProgress(data) {
    progressSection.hidden = false;
    progressStatus.textContent = data.status_label || data.status;
    progressPercentLabel.textContent = `${data.progress_percent}%`;
    progressBar.value = data.progress_percent;
    progTotal.textContent = String(data.total_recipients);
    progProcessed.textContent = String(data.processed);
    progAccepted.textContent = String(data.accepted);
    progFailed.textContent = String(data.failed);

    summaryBanner.textContent = data.summary_text || "";
    setActiveStep(3, Boolean(data.is_finished));
    if (data.is_finished) {
      summaryBanner.className =
        data.failed > 0 ? "alert alert-info" : "alert alert-success";
      if (state.pollTimer) {
        clearInterval(state.pollTimer);
        state.pollTimer = null;
      }
    } else {
      summaryBanner.className = "alert alert-info";
    }
  }

  function startProgressPolling(campaignId) {
    if (state.pollTimer) {
      clearInterval(state.pollTimer);
    }
    const fetchProgress = async () => {
      try {
        const resp = await fetch(`/api/campaigns/${campaignId}/progress/`);
        if (!resp.ok) {
          return;
        }
        const data = await resp.json();
        if (data.ok) {
          renderProgress(data);
        }
      } catch (_err) {
        // Keep polling gracefully on transient network hiccups.
      }
    };
    state.pollTimer = setInterval(fetchProgress, 600);
  }

  fileInput.addEventListener("change", () => {
    const file = fileInput.files && fileInput.files[0];
    resetUploadState();
    hideAlert(uploadFeedback);
    if (file) {
      selectedFileName.textContent = file.name;
      selectedFileRow.hidden = false;
      // Validate automatically upon file selection WITHOUT sending any emails.
      uploadSelectedFile();
    } else {
      selectedFileRow.hidden = true;
    }
  });

  ["dragenter", "dragover"].forEach((evtName) => {
    dropzone.addEventListener(evtName, (event) => {
      event.preventDefault();
      dropzone.classList.add("is-dragover");
    });
  });

  ["dragleave", "drop"].forEach((evtName) => {
    dropzone.addEventListener(evtName, (event) => {
      event.preventDefault();
      dropzone.classList.remove("is-dragover");
    });
  });

  dropzone.addEventListener("drop", (event) => {
    if (event.dataTransfer && event.dataTransfer.files.length > 0) {
      fileInput.files = event.dataTransfer.files;
      fileInput.dispatchEvent(new Event("change"));
    }
  });

  uploadBtn.addEventListener("click", uploadSelectedFile);

  presetSelect.addEventListener("change", () => {
    const chosen = presetTemplates.find((tpl) => tpl.id === presetSelect.value);
    if (chosen) {
      subjectInput.value = chosen.subject;
      messageInput.value = chosen.message;
      updatePreview();
      updateSendButtonState();
    }
  });

  insertNameBtn.addEventListener("click", () => {
    const placeholder = "{{Name}}";
    const start = messageInput.selectionStart ?? messageInput.value.length;
    const end = messageInput.selectionEnd ?? messageInput.value.length;
    const current = messageInput.value;
    messageInput.value =
      current.slice(0, start) + placeholder + current.slice(end);
    messageInput.focus();
    const cursorPos = start + placeholder.length;
    messageInput.setSelectionRange(cursorPos, cursorPos);
    updatePreview();
    updateSendButtonState();
  });

  [subjectInput, messageInput].forEach((el) => {
    el.addEventListener("input", () => {
      updatePreview();
      updateSendButtonState();
    });
  });

  consentConfirmed.addEventListener("change", updateSendButtonState);

  campaignForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (state.isSending || state.dispatched || sendBtn.disabled) {
      return;
    }

    state.isSending = true;
    sendBtn.disabled = true;
    sendBtn.textContent = "STARTING CAMPAIGN...";
    hideAlert(sendFeedback);

    try {
      const response = await fetch("/api/campaigns/send/", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-CSRFToken": getCsrfToken(),
        },
        body: JSON.stringify({
          upload_id: state.uploadId,
          idempotency_key: state.idempotencyKey,
          subject: subjectInput.value,
          message: messageInput.value,
          include_unsubscribe: includeUnsubscribe.checked,
          consent_confirmed: consentConfirmed.checked,
        }),
      });
      const data = await response.json();

      if (!response.ok || !data.ok) {
        showAlert(sendFeedback, "error", data.error || "Failed to start email campaign.");
        return;
      }

      state.dispatched = true;
      renderProgress(data);
      progressSection.scrollIntoView({ behavior: "smooth", block: "nearest" });
      if (!data.is_finished) {
        startProgressPolling(data.campaign_id);
      }
    } catch (_err) {
      showAlert(sendFeedback, "error", "Network error while starting campaign.");
    } finally {
      state.isSending = false;
      sendBtn.textContent = state.dispatched ? "CAMPAIGN STARTED" : "SEND EMAILS";
      updateSendButtonState();
    }
  });

  // Pre-populate default preset for convenience while keeping fields fully editable.
  if (presetTemplates.length > 0 && !subjectInput.value && !messageInput.value) {
    presetSelect.value = presetTemplates[0].id;
    subjectInput.value = presetTemplates[0].subject;
    messageInput.value = presetTemplates[0].message;
  }
  updatePreview();
  updateSendButtonState();
})();
