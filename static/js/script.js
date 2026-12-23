(() => {
  const startButton = document.querySelector("#start-camera");
  if (!startButton) return;

  const stopButton = document.querySelector("#stop-camera");
  const chooseImageButton = document.querySelector("#choose-qr-image");
  const fileInput = document.querySelector("#qr-file");
  const video = document.querySelector("#camera");
  const notice = document.querySelector("#scan-notice");
  const form = document.querySelector("#attendance-form");
  const payload = document.querySelector("#qr-payload");
  const textInput = document.querySelector("#qr-text");
  const textSubmit = document.querySelector("#submit-text");
  const canvas = document.createElement("canvas");
  const context = canvas.getContext("2d", { willReadFrequently: true });
  let stream = null;
  let stopped = true;
  let cameraRequestId = 0;

  let detector = null;
  if ("BarcodeDetector" in window) {
    try {
      detector = new BarcodeDetector({ formats: ["qr_code"] });
    } catch (_) {
      detector = null;
    }
  }

  function setNotice(message) {
    notice.textContent = message;
  }

  function stopCamera() {
    stopped = true;
    cameraRequestId += 1;
    if (stream) stream.getTracks().forEach(track => track.stop());
    stream = null;
    video.srcObject = null;
    video.hidden = true;
    startButton.disabled = false;
    if (stopButton) stopButton.disabled = true;
  }

  function submit(value) {
    if (!value) return;
    stopCamera();
    payload.value = value;
    form.submit();
  }

  function sourceSize(source) {
    return {
      width: source.videoWidth || source.naturalWidth || source.width || 0,
      height: source.videoHeight || source.naturalHeight || source.height || 0,
    };
  }

  function decodeWithJsQr(source) {
    if (!context || typeof window.jsQR !== "function") return null;

    const { width, height } = sourceSize(source);
    if (!width || !height) return null;

    const scale = Math.min(1, 1600 / Math.max(width, height));
    canvas.width = Math.max(1, Math.round(width * scale));
    canvas.height = Math.max(1, Math.round(height * scale));
    context.drawImage(source, 0, 0, canvas.width, canvas.height);

    const result = window.jsQR(
      context.getImageData(0, 0, canvas.width, canvas.height).data,
      canvas.width,
      canvas.height,
      { inversionAttempts: "attemptBoth" },
    );
    return result?.data || null;
  }

  async function detect(source) {
    if (detector) {
      try {
        const codes = await detector.detect(source);
        if (codes.length && codes[0].rawValue) {
          submit(codes[0].rawValue);
          return true;
        }
      } catch (_) {
        // jsQR below is used when the browser implementation cannot read this source.
      }
    }

    try {
      const value = decodeWithJsQr(source);
      if (value) {
        submit(value);
        return true;
      }
    } catch (_) {
      // The caller shows a friendly message after a failed scan.
    }
    return false;
  }

  async function loadImage(file) {
    if ("createImageBitmap" in window) {
      try {
        const bitmap = await createImageBitmap(file);
        return { source: bitmap, release: () => bitmap.close() };
      } catch (_) {
        // Fall through to an HTML image, which supports more browser combinations.
      }
    }

    const imageUrl = URL.createObjectURL(file);
    const image = new Image();
    try {
      await new Promise((resolve, reject) => {
        image.onload = resolve;
        image.onerror = reject;
        image.src = imageUrl;
      });
      return { source: image, release: () => URL.revokeObjectURL(imageUrl) };
    } catch (error) {
      URL.revokeObjectURL(imageUrl);
      throw error;
    }
  }

  chooseImageButton?.addEventListener("click", () => fileInput.click());

  stopButton?.addEventListener("click", () => {
    if (!stream && stopped) return;
    stopCamera();
    setNotice("Đã tắt camera.");
  });

  fileInput.addEventListener("change", async event => {
    stopCamera();
    const file = event.target.files[0];
    if (!file) return;
    if (file.type && !file.type.startsWith("image/")) {
      setNotice("Hãy chọn một ảnh QR (PNG, JPG hoặc WebP).");
      event.target.value = "";
      return;
    }

    setNotice("Đã chọn ảnh, đang đọc mã QR…");
    let image;
    try {
      image = await loadImage(file);
      const found = await detect(image.source);
      if (!found) setNotice("Chưa đọc được QR. Hãy chọn ảnh rõ, đủ bốn góc mã và không bị mờ.");
    } catch (_) {
      setNotice("Không thể mở ảnh này. Hãy thử lại bằng ảnh PNG, JPG hoặc WebP.");
    } finally {
      image?.release();
      event.target.value = "";
    }
  });

  startButton.addEventListener("click", async () => {
    if (!navigator.mediaDevices?.getUserMedia) {
      setNotice("Trình duyệt không hỗ trợ camera. Hãy chọn ảnh QR.");
      return;
    }
    if (!detector && typeof window.jsQR !== "function") {
      setNotice("Trình duyệt chưa tải được bộ quét QR. Hãy kiểm tra mạng hoặc dán dữ liệu QR thủ công.");
      return;
    }

    stopCamera();
    stopped = false;
    startButton.disabled = true;
    const requestId = ++cameraRequestId;
    try {
      const openedStream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: { ideal: "environment" } } });
      if (stopped || requestId !== cameraRequestId) {
        openedStream.getTracks().forEach(track => track.stop());
        return;
      }
      stream = openedStream;
      video.srcObject = stream;
      video.hidden = false;
      await video.play();
      if (stopped || requestId !== cameraRequestId) return;
      if (stopButton) stopButton.disabled = false;
      setNotice("Đưa mã QR vào khung hình…");
      const scanFrame = async () => {
        if (stopped || !stream) return;
        const found = await detect(video);
        if (!found && !stopped) window.setTimeout(scanFrame, 250);
      };
      scanFrame();
    } catch (_) {
      if (requestId === cameraRequestId) {
        stopCamera();
        setNotice("Không mở được camera. Kiểm tra quyền camera hoặc chọn ảnh QR.");
      }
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
