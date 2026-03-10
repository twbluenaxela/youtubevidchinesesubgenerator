document.addEventListener("DOMContentLoaded", () => {
    const form = document.getElementById("submitForm");
    const urlInput = document.getElementById("urlInput");
    const modelSelect = document.getElementById("modelSelect");
    const submitBtn = document.getElementById("submitBtn");
    const btnText = submitBtn.querySelector(".btn-text");
    const btnTextLoading = submitBtn.querySelector(".btn-text-loading");

    const progressSection = document.getElementById("progressSection");
    const progressBar = document.getElementById("progressBar");
    const statusText = document.getElementById("statusText");
    const steps = document.querySelectorAll(".step");

    const resultSection = document.getElementById("resultSection");
    const downloadVideoBtn = document.getElementById("downloadVideoBtn");
    const downloadSrtBtn = document.getElementById("downloadSrtBtn");
    const newJobBtn = document.getElementById("newJobBtn");

    const errorSection = document.getElementById("errorSection");
    const errorText = document.getElementById("errorText");
    const retryBtn = document.getElementById("retryBtn");

    const STEP_ORDER = ["downloading", "transcribing", "translating", "burning"];
    const STEP_PROGRESS = { downloading: 15, transcribing: 45, translating: 70, burning: 90, done: 100 };

    let pollInterval = null;

    form.addEventListener("submit", async (e) => {
        e.preventDefault();

        const url = urlInput.value.trim();
        if (!url) return;

        // Reset UI
        hideAll();
        setSubmitLoading(true);
        progressSection.style.display = "block";
        resetSteps();
        progressBar.style.width = "5%";
        statusText.textContent = "Submitting job...";

        try {
            const res = await fetch("/api/submit", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ url, model: modelSelect.value }),
            });
            const data = await res.json();

            if (!res.ok) {
                throw new Error(data.error || "Failed to submit job");
            }

            startPolling(data.job_id);
        } catch (err) {
            showError(err.message);
        }
    });

    newJobBtn.addEventListener("click", resetAll);
    retryBtn.addEventListener("click", resetAll);

    function startPolling(jobId) {
        pollInterval = setInterval(async () => {
            try {
                const res = await fetch(`/api/status/${jobId}`);
                const data = await res.json();

                if (!res.ok) {
                    throw new Error(data.error || "Failed to fetch status");
                }

                updateProgress(data);

                if (data.status === "done") {
                    clearInterval(pollInterval);
                    pollInterval = null;
                    showResult(jobId);
                } else if (data.status === "error") {
                    clearInterval(pollInterval);
                    pollInterval = null;
                    showError(data.error || data.progress);
                }
            } catch (err) {
                // Network blip — keep polling
            }
        }, 1500);
    }

    function updateProgress(data) {
        const { status, progress } = data;
        statusText.textContent = progress || "";

        // Update step indicators
        const currentIdx = STEP_ORDER.indexOf(status);
        steps.forEach((stepEl) => {
            const stepName = stepEl.dataset.step;
            const stepIdx = STEP_ORDER.indexOf(stepName);
            stepEl.classList.remove("active", "done");
            if (stepIdx < currentIdx) {
                stepEl.classList.add("done");
            } else if (stepIdx === currentIdx) {
                stepEl.classList.add("active");
            }
        });

        // Update progress bar
        const pct = STEP_PROGRESS[status] || 5;
        progressBar.style.width = pct + "%";
    }

    function showResult(jobId) {
        progressSection.style.display = "none";
        resultSection.style.display = "block";
        downloadVideoBtn.href = `/api/download/${jobId}`;
        downloadSrtBtn.href = `/api/download_srt/${jobId}`;
        setSubmitLoading(false);
    }

    function showError(message) {
        progressSection.style.display = "none";
        errorSection.style.display = "block";
        errorText.textContent = message;
        setSubmitLoading(false);
    }

    function hideAll() {
        progressSection.style.display = "none";
        resultSection.style.display = "none";
        errorSection.style.display = "none";
    }

    function resetAll() {
        hideAll();
        setSubmitLoading(false);
        urlInput.value = "";
        resetSteps();
        progressBar.style.width = "0%";
        statusText.textContent = "";
    }

    function resetSteps() {
        steps.forEach((s) => s.classList.remove("active", "done"));
    }

    function setSubmitLoading(loading) {
        submitBtn.disabled = loading;
        btnText.style.display = loading ? "none" : "inline";
        btnTextLoading.style.display = loading ? "inline" : "none";
    }
});
