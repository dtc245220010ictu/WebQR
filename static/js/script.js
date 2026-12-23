(() => {
  const startButton = document.querySelector("#start-camera");
  if (!startButton) return;

  const fileInput = document.querySelector("#qr-file");
  const video = document.querySelector("#camera");
  const notice = document.querySelector("#scan-notice");
  const form = document.querySelector("#attendance-form");
  const payload = document.querySelector("#qr-payload");
  const textInput = document.querySelector("#qr-text");
  const textSubmit = document.querySelector("#submit-text");
  let stream = null;
  let stopped = false;

  const supportsDetector = "BarcodeDetector" in window;
  const detector = supportsDetector ? new BarcodeDetector({ formats: ["qr_code"] }) : null;

  function setNotice(message) {
    notice.textContent = message;
  }

  function stopCamera() {
    stopped = true;
    if (stream) stream.getTracks().forEach(track => track.stop());
    stream = null;
    video.srcObject = null;
    video.hidden = true;
  }

  function submit(value) {
    if (!value) return;
    stopCamera();
    payload.value = value;
    form.submit();
  }

  async function detect(source) {
    if (!detector) {
      setNotice("Trình duyệt chưa hỗ trợ quét QR. Hãy dùng Chrome/Edge mới hoặc dán dữ liệu QR.");
      return false;
    }
    const codes = await detector.detect(source);
    if (codes.length && codes[0].rawValue) {
      submit(codes[0].rawValue);
      return true;
    }
    return false;
  }

  fileInput.addEventListener("change", async event => {
    stopCamera();
    const file = event.target.files[0];
    if (!file) return;
    try {
      const bitmap = await createImageBitmap(file);
      const found = await detect(bitmap);
      bitmap.close();
      if (!found && detector) setNotice("Chưa đọc được QR. Hãy chọn ảnh rõ đủ bốn góc mã.");
    } catch (_) {
      setNotice("Không thể đọc ảnh này. Hãy thử ảnh PNG hoặc JPG khác.");
    }
    event.target.value = "";
  });

  startButton.addEventListener("click", async () => {
    if (!navigator.mediaDevices?.getUserMedia) {
      setNotice("Trình duyệt không hỗ trợ camera. Hãy chọn ảnh QR.");
      return;
    }
    if (!detector) {
      setNotice("Trình duyệt chưa hỗ trợ quét QR bằng camera. Hãy dùng Chrome/Edge mới hoặc chọn ảnh QR.");
      return;
    }
    stopCamera();
    stopped = false;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: { ideal: "environment" } } });
      video.srcObject = stream;
      video.hidden = false;
      await video.play();
      setNotice("Đưa mã QR vào khung hình…");
      const scanFrame = async () => {
        if (stopped || !stream) return;
        try {
          const found = await detect(video);
          if (!found) window.setTimeout(scanFrame, 250);
        } catch (_) {
          setNotice("Camera không đọc được mã. Hãy giữ mã rõ và đủ sáng.");
          window.setTimeout(scanFrame, 400);
        }
      };
      scanFrame();
    } catch (_) {
      setNotice("Không mở được camera. Kiểm tra quyền camera hoặc chọn ảnh QR.");
    }
  });

  textSubmit.addEventListener("click", () => {
    const value = textInput.value.trim();
    if (!value) {
      setNotice("Hãy dán dữ liệu QR trước khi gửi.");
      return;
    }
    submit(value);
  });

  window.addEventListener("pagehide", stopCamera, { once: true });
})();
