(() => {
  const image = document.querySelector("#live-qr[data-refresh-url]");
  if (!image) return;

  const timer = document.querySelector("#qr-timer");
  let validUntil = null;
  let stopped = false;

  function updateCountdown() {
    if (!timer || !validUntil) return;
    const seconds = Math.max(0, Math.ceil((validUntil - Date.now()) / 1000));
    timer.textContent = seconds
      ? `Mã hiện tại đổi sau ${seconds} giây · QR cũ sẽ bị từ chối.`
      : "Đang tạo mã QR mới…";
  }

  async function refresh() {
    if (stopped) return;
    try {
      const response = await fetch(image.dataset.refreshUrl, {
        cache: "no-store",
        credentials: "same-origin",
      });
      if (!response.ok) {
        stopped = true;
        if (timer) timer.textContent = "Phiên điểm danh đã kết thúc hoặc không còn hiệu lực.";
        return;
      }
      const data = await response.json();
      image.src = `data:image/png;base64,${data.image}`;
      validUntil = new Date(data.valid_until).getTime();
      updateCountdown();
    } catch (_) {
      if (timer) timer.textContent = "Không thể làm mới QR. Kiểm tra kết nối và tải lại trang.";
    }
  }

  refresh();
  const refreshInterval = window.setInterval(refresh, 5000);
  const countdownInterval = window.setInterval(updateCountdown, 500);
  window.addEventListener("pagehide", () => {
    stopped = true;
    window.clearInterval(refreshInterval);
    window.clearInterval(countdownInterval);
  }, { once: true });
})();
