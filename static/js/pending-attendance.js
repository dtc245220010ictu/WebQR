(() => {
  const card = document.querySelector("#pending-attendance-card[data-status-url]");
  if (!card || card.dataset.approved === "true") return;

  const title = document.querySelector("#pending-title");
  const eyebrow = document.querySelector("#pending-eyebrow");
  const message = document.querySelector("#pending-message");
  const status = document.querySelector("#pending-status");
  const icon = document.querySelector("#pending-icon");
  const note = document.querySelector("#pending-refresh-note");
  const successLink = document.querySelector("#pending-success-link");
  let intervalId = null;

  function showApproved(data) {
    card.classList.add("is-approved");
    card.dataset.approved = "true";
    title.textContent = "Giảng viên đã điểm danh cho bạn";
    eyebrow.textContent = "ĐÃ ĐƯỢC XÁC NHẬN";
    message.textContent = "Yêu cầu điểm danh của bạn đã được giảng viên duyệt và đã lưu vào lịch sử.";
    status.textContent = "Có mặt (GV xác nhận)";
    icon.textContent = "✓";
    note.hidden = true;
    successLink.href = data.success_url;
    successLink.hidden = false;
    if (intervalId) window.clearInterval(intervalId);
  }

  async function refreshStatus() {
    try {
      const response = await fetch(card.dataset.statusUrl, { cache: "no-store", credentials: "same-origin" });
      if (!response.ok) return;
      const data = await response.json();
      if (data.status === "approved") showApproved(data);
    } catch (_) {
      // Lần cập nhật sau sẽ thử lại khi kết nối được khôi phục.
    }
  }

  refreshStatus();
  intervalId = window.setInterval(refreshStatus, 5000);
  window.addEventListener("pagehide", () => {
    if (intervalId) window.clearInterval(intervalId);
  }, { once: true });
})();
