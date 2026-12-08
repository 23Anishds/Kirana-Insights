/**
 * Kirana Insight — phone barcode receiving flow.
 * Scan -> look up barcode -> add received quantities -> commit one atomic batch.
 */
(() => {
  "use strict";

  const state = {
    scanner: null,
    scanning: false,
    cameraStarting: false,
    audioCtx: null,
    currentProduct: null,
    currentQty: 1,
    unknownBarcode: "",
    items: [],
    lastCode: "",
    lastCodeAt: 0,
  };

  const $ = (id) => document.getElementById(id);
  const BARCODE_FORMATS = () => {
    const F = window.Html5QrcodeSupportedFormats;
    if (!F) return undefined;
    return [F.EAN_13, F.EAN_8, F.UPC_A, F.UPC_E, F.CODE_128, F.CODE_39, F.ITF].filter(
      (v) => typeof v !== "undefined"
    );
  };

  // ------------------------------------------------------------ small utilities
  let toastTimer = null;
  function toast(message, isError = false) {
    const el = $("toast");
    el.textContent = message;
    el.classList.toggle("error", !!isError);
    el.classList.add("show");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.remove("show"), 2600);
  }

  function beep(success = true) {
    try {
      if (!state.audioCtx) return;
      const ctx = state.audioCtx;
      if (ctx.state === "suspended") ctx.resume();
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = "sine";
      osc.frequency.value = success ? 880 : 240;
      gain.gain.setValueAtTime(0.08, ctx.currentTime);
      gain.gain.exponentialRampToValueAtTime(0.0001, ctx.currentTime + 0.16);
      osc.connect(gain).connect(ctx.destination);
      osc.start();
      osc.stop(ctx.currentTime + 0.17);
    } catch (_) {
      /* audio is a nice-to-have */
    }
  }

  function vibrate(ms = 30) {
    if (navigator.vibrate) navigator.vibrate(ms);
  }

  function setConnection(online) {
    const pill = $("conn-pill");
    pill.textContent = online ? "Online" : "Offline";
    pill.classList.toggle("online", online);
    pill.classList.toggle("offline", !online);
  }

  async function apiJson(url, options = {}) {
    const res = await fetch(url, {
      ...options,
      headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    });
    let body = null;
    try {
      body = await res.json();
    } catch (_) {
      body = null;
    }
    if (!res.ok) {
      const message = (body && (body.detail || body.message)) || `Request failed (${res.status})`;
      const error = new Error(message);
      error.status = res.status;
      error.body = body;
      throw error;
    }
    return body;
  }

  // ------------------------------------------------------------ camera
  async function startCamera() {
    if (state.scanning || state.cameraStarting) return;
    state.cameraStarting = true;
    hideCameraHint();

    if (!window.isSecureContext) {
      showCameraHint(
        "Camera access needs HTTPS when opening this page from your phone. " +
          "Use the manual barcode entry below, or follow the HTTPS setup in the README."
      );
    }

    try {
      if (!state.audioCtx && (window.AudioContext || window.webkitAudioContext)) {
        state.audioCtx = new (window.AudioContext || window.webkitAudioContext)();
      }
      if (state.audioCtx && state.audioCtx.state === "suspended") await state.audioCtx.resume();

      if (!state.scanner) {
        state.scanner = new Html5Qrcode("reader", {
          formatsToSupport: BARCODE_FORMATS(),
          experimentalFeatures: { useBarCodeDetectorIfSupported: true },
          verbose: false,
        });
      }

      const qrbox = (vw, vh) => ({
        width: Math.floor(Math.min(vw * 0.9, 340)),
        height: Math.floor(Math.min(vh * 0.52, 190)),
      });

      await state.scanner.start(
        { facingMode: "environment" },
        { fps: 10, qrbox, aspectRatio: 1.333 },
        onDecoded,
        () => {} // per-frame decode misses are normal
      );

      state.scanning = true;
      $("camera-placeholder").classList.add("hidden");
      $("scan-line").hidden = false;
      $("btn-start").hidden = true;
      $("btn-stop").hidden = false;
      setTorchVisible(true);
    } catch (err) {
      console.error("Camera start failed", err);
      const msg = String(err && err.message ? err.message : err);
      if (/permission|denied|notallowed/i.test(msg)) {
        showCameraHint("Camera permission was denied. Allow camera access for this site and try again.");
      } else if (!window.isSecureContext) {
        showCameraHint(
          "This browser blocks the camera on plain http:// LAN addresses. Use HTTPS (see README) or the manual entry below."
        );
      } else {
        showCameraHint("Could not start the camera. You can still enter the barcode manually below.");
      }
      $("camera-placeholder").classList.remove("hidden");
    } finally {
      state.cameraStarting = false;
    }
  }

  async function stopCamera() {
    if (!state.scanner || !state.scanning) return;
    try {
      await state.scanner.stop();
    } catch (_) {
      /* ignore */
    }
    state.scanning = false;
    $("scan-line").hidden = true;
    $("camera-placeholder").classList.remove("hidden");
    $("btn-start").hidden = false;
    $("btn-stop").hidden = true;
    setTorchVisible(false);
  }

  function setTorchVisible(visible) {
    const btn = $("btn-torch");
    let caps = null;
    try {
      caps = state.scanner && state.scanner.getRunningTrackCapabilities
        ? state.scanner.getRunningTrackCapabilities()
        : null;
    } catch (_) {
      caps = null;
    }
    btn.hidden = !visible || !caps || !("torch" in caps);
  }

  async function toggleTorch() {
    if (!state.scanner || !state.scanning) return;
    const current = state.scanner.getRunningTrackSettings
      ? state.scanner.getRunningTrackSettings()
      : {};
    try {
      await state.scanner.applyVideoConstraints({ advanced: [{ torch: !current.torch }] });
    } catch (_) {
      toast("Torch is not available on this camera", true);
    }
  }

  function pauseCamera() {
    if (!state.scanner || !state.scanning) return;
    try {
      state.scanner.pause(true);
    } catch (_) {
      /* ignore */
    }
  }

  function resumeCamera() {
    if (!state.scanner || !state.scanning) return;
    try {
      state.scanner.resume();
    } catch (_) {
      /* ignore */
    }
  }

  function showCameraHint(text) {
    const el = $("camera-hint");
    el.textContent = text;
    el.hidden = false;
  }
  function hideCameraHint() {
    $("camera-hint").hidden = true;
  }

  // ------------------------------------------------------------ scan handling
  function onDecoded(text) {
    const code = String(text || "").trim();
    if (!code) return;
    const now = Date.now();
    if (code === state.lastCode && now - state.lastCodeAt < 1800) return;
    state.lastCode = code;
    state.lastCodeAt = now;
    vibrate(25);
    lookupBarcode(code);
  }

  async function lookupBarcode(code) {
    try {
      const data = await apiJson(`/api/barcode/${encodeURIComponent(code)}`);
      if (data && data.found) {
        beep(true);
        hideUnknown();
        showProduct(data.product, data.live_stock);
      }
    } catch (err) {
      if (err.status === 404) {
        beep(false);
        hideResult();
        showUnknown(code);
        return;
      }
      toast(err.message || "Lookup failed", true);
    }
  }

  function showProduct(product, liveStock) {
    state.currentProduct = product;
    state.currentQty = 1;
    $("result-name").textContent = product.name;
    $("result-meta").textContent = `${product.category} · ₹${Number(product.selling_price).toFixed(2)} · ${product.shelf_section}`;
    $("result-stock").textContent = String(liveStock);
    $("result-qty").value = "1";
    $("scan-result").hidden = false;
    pauseCamera();
    $("scan-result").scrollIntoView({ behavior: "smooth", block: "nearest" });
  }

  function hideResult() {
    if (!$("scan-result").hidden) resumeCamera();
    $("scan-result").hidden = true;
    state.currentProduct = null;
  }

  function changeResultQty(delta) {
    let qty = parseInt($("result-qty").value || "1", 10) || 1;
    qty = Math.max(1, Math.min(9999, qty + delta));
    $("result-qty").value = String(qty);
  }

  function readResultQty() {
    let qty = parseInt($("result-qty").value || "1", 10);
    if (!Number.isFinite(qty) || qty < 1) qty = 1;
    if (qty > 9999) qty = 9999;
    $("result-qty").value = String(qty);
    return qty;
  }

  function addCurrentProduct() {
    if (!state.currentProduct) return;
    const qty = readResultQty();
    const { product_id: productId, name, selling_price: price } = state.currentProduct;
    addItem(productId, name, qty, price);
    hideResult();
    toast(`${qty} × ${name} added`);
  }

  // ------------------------------------------------------------ receiving list
  function addItem(productId, name, qty, price) {
    const existing = state.items.find((it) => it.product_id === productId);
    if (existing) {
      existing.qty = Math.min(9999, existing.qty + qty);
    } else {
      state.items.push({
        product_id: productId,
        name,
        qty: Math.max(1, qty),
        price: Number(price) || 0,
      });
    }
    renderList();
  }

  function changeItemQty(productId, delta) {
    const item = state.items.find((it) => it.product_id === productId);
    if (!item) return;
    item.qty = Math.max(1, Math.min(9999, item.qty + delta));
    renderList();
  }

  function removeItem(productId) {
    state.items = state.items.filter((it) => it.product_id !== productId);
    renderList();
  }

  function renderList() {
    const container = $("receive-list");
    container.innerHTML = "";

    if (!state.items.length) {
      const empty = document.createElement("p");
      empty.className = "empty";
      empty.textContent = "Scan a barcode to start a delivery.";
      container.appendChild(empty);
    } else {
      state.items.forEach((item) => {
        const row = document.createElement("div");
        row.className = "receive-row";

        const nameWrap = document.createElement("div");
        nameWrap.className = "row-name";
        const strong = document.createElement("strong");
        strong.textContent = item.name;
        const sub = document.createElement("span");
        sub.textContent = `₹${item.price.toFixed(2)} · ${item.product_id}`;
        nameWrap.append(strong, sub);

        const stepper = document.createElement("div");
        stepper.className = "stepper";
        const minus = document.createElement("button");
        minus.type = "button";
        minus.textContent = "−";
        minus.setAttribute("aria-label", `Decrease ${item.name}`);
        minus.disabled = item.qty <= 1;
        minus.addEventListener("click", () => changeItemQty(item.product_id, -1));
        const qty = document.createElement("span");
        qty.textContent = String(item.qty);
        const plus = document.createElement("button");
        plus.type = "button";
        plus.textContent = "+";
        plus.setAttribute("aria-label", `Increase ${item.name}`);
        plus.addEventListener("click", () => changeItemQty(item.product_id, 1));
        stepper.append(minus, qty, plus);

        const remove = document.createElement("button");
        remove.type = "button";
        remove.className = "remove-btn";
        remove.textContent = "✕";
        remove.setAttribute("aria-label", `Remove ${item.name}`);
        remove.addEventListener("click", () => removeItem(item.product_id));

        row.append(nameWrap, stepper, remove);
        container.appendChild(row);
      });
    }

    const totalUnits = state.items.reduce((sum, it) => sum + it.qty, 0);
    $("total-units").textContent = String(totalUnits);
    $("list-badge").textContent = `${state.items.length} item${state.items.length === 1 ? "" : "s"}`;
    $("btn-done").disabled = state.items.length === 0;
  }

  // ------------------------------------------------------------ unknown barcode
  function showUnknown(code) {
    state.unknownBarcode = code;
    $("unknown-code").textContent = code;
    $("new-name").value = "";
    $("new-price").value = "40";
    $("new-qty").value = "1";
    $("unknown-card").hidden = false;
    pauseCamera();
    $("unknown-card").scrollIntoView({ behavior: "smooth", block: "nearest" });
    $("new-name").focus({ preventScroll: true });
  }

  function hideUnknown() {
    if (!$("unknown-card").hidden) resumeCamera();
    $("unknown-card").hidden = true;
    state.unknownBarcode = "";
  }

  async function createUnknownProduct() {
    const name = $("new-name").value.trim();
    const price = parseFloat($("new-price").value || "0");
    const qty = Math.max(1, parseInt($("new-qty").value || "1", 10) || 1);
    if (!name) {
      toast("Enter a product name", true);
      $("new-name").focus();
      return;
    }
    if (!Number.isFinite(price) || price <= 0) {
      toast("Enter a valid selling price", true);
      $("new-price").focus();
      return;
    }

    const btn = $("btn-create-product");
    btn.disabled = true;
    btn.textContent = "Creating…";
    try {
      await apiJson("/api/catalog", {
        method: "POST",
        body: JSON.stringify({
          name,
          price,
          stock: 0,
          category: $("new-category").value,
          shelf_section: $("new-section").value,
          barcode: state.unknownBarcode,
        }),
      });
      const lookup = await apiJson(`/api/barcode/${encodeURIComponent(state.unknownBarcode)}`);
      addItem(lookup.product.product_id, lookup.product.name, qty, lookup.product.selling_price);
      hideUnknown();
      beep(true);
      toast(`${name} created and added to receiving list`);
    } catch (err) {
      toast(err.message || "Could not create product", true);
    } finally {
      btn.disabled = false;
      btn.textContent = "Create & add";
    }
  }

  // ------------------------------------------------------------ commit
  async function commitReceiving() {
    if (!state.items.length) return;
    const btn = $("btn-done");
    btn.disabled = true;
    btn.textContent = "Updating stock…";

    if (state.scanning) await stopCamera();

    try {
      const result = await apiJson("/api/stock/receive", {
        method: "POST",
        body: JSON.stringify({
          items: state.items.map((it) => ({ product_id: it.product_id, qty: it.qty })),
          note: "Phone barcode scan",
        }),
      });
      showSuccess(result);
      state.items = [];
      renderList();
      beep(true);
      vibrate([40, 60, 40]);
    } catch (err) {
      toast(err.message || "Could not update stock", true);
      btn.disabled = false;
    } finally {
      btn.textContent = "Done — Update Stock";
    }
  }

  function showSuccess(result) {
    const summary = $("success-summary");
    const list = $("success-items");
    list.innerHTML = "";
    summary.textContent = `${result.total_units} unit${result.total_units === 1 ? "" : "s"} received across ${result.items.length} product${result.items.length === 1 ? "" : "s"}.`;

    result.items.forEach((item) => {
      const row = document.createElement("div");
      const name = document.createElement("span");
      name.textContent = item.name;
      const stock = document.createElement("strong");
      stock.textContent = `+${item.added} → ${item.new_stock}`;
      row.append(name, stock);
      list.appendChild(row);
    });

    $("success-overlay").hidden = false;
  }

  function resetAfterSuccess() {
    $("success-overlay").hidden = true;
    hideResult();
    hideUnknown();
    renderList();
  }

  // ------------------------------------------------------------ wiring
  function init() {
    renderList();
    setConnection(navigator.onLine);

    $("btn-start").addEventListener("click", startCamera);
    $("btn-stop").addEventListener("click", stopCamera);
    $("btn-torch").addEventListener("click", toggleTorch);
    $("btn-close-result").addEventListener("click", hideResult);
    $("btn-qty-minus").addEventListener("click", () => {
      const qty = Math.max(1, readResultQty() - 1);
      $("result-qty").value = String(qty);
    });
    $("btn-qty-plus").addEventListener("click", () => changeResultQty(1));
    $("result-qty").addEventListener("change", readResultQty);
    $("btn-add-item").addEventListener("click", addCurrentProduct);
    $("btn-dismiss-unknown").addEventListener("click", hideUnknown);
    $("btn-create-product").addEventListener("click", createUnknownProduct);
    $("btn-done").addEventListener("click", commitReceiving);
    $("btn-scan-another").addEventListener("click", resetAfterSuccess);

    $("btn-manual-lookup").addEventListener("click", () => {
      const code = $("manual-code").value.trim();
      if (!code) {
        toast("Enter a barcode number", true);
        return;
      }
      lookupBarcode(code);
    });
    $("manual-code").addEventListener("keydown", (event) => {
      if (event.key === "Enter") {
        event.preventDefault();
        $("btn-manual-lookup").click();
      }
    });

    window.addEventListener("online", () => setConnection(true));
    window.addEventListener("offline", () => setConnection(false));
    window.addEventListener("pagehide", () => {
      if (state.scanner && state.scanning) state.scanner.stop().catch(() => {});
    });
  }

  document.addEventListener("DOMContentLoaded", init);
})();
