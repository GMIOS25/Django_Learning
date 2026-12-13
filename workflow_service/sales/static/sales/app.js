(function () {
  "use strict";

  const STORAGE_TOKEN_KEY = "soa_lab6_jwt_token";
  const STORAGE_USER_KEY = "soa_lab6_user";

  const state = {
    token: localStorage.getItem(STORAGE_TOKEN_KEY) || "",
    user: JSON.parse(localStorage.getItem(STORAGE_USER_KEY) || "null"),
    products: [],
    orders: [],
    cart: [], // [{product_id, name, price, max_quantity, quantity}]
    traces: [],
    traceCollapsed: false,
    selectedReportOrder: null,
    preselectReportOrderId: null,
  };

  // ------------------------------------------------------------------
  // UTILITIES
  // ------------------------------------------------------------------
  function escapeHtml(value) {
    return String(value ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function formatVnd(amount) {
    const num = Number(amount || 0);
    return new Intl.NumberFormat("vi-VN", {
      style: "currency",
      currency: "VND",
      maximumFractionDigits: 0,
    }).format(num);
  }

  function formatDate(iso) {
    if (!iso) return "—";
    try {
      return new Date(iso).toLocaleString("vi-VN");
    } catch {
      return iso;
    }
  }

  function showToast(message, type = "info") {
    const container = document.getElementById("toastContainer");
    const toast = document.createElement("div");
    toast.className = `toast ${type}`;
    toast.textContent = message;
    container.appendChild(toast);
    setTimeout(() => {
      toast.remove();
    }, 4000);
  }

  function appendTraces(newTraces) {
    if (!Array.isArray(newTraces) || newTraces.length === 0) return;
    state.traces = [...newTraces, ...state.traces].slice(0, 60);
    renderTraces();
  }

  async function apiCall(url, options = {}) {
    const headers = { ...(options.headers || {}) };
    if (options.body && !headers["Content-Type"]) {
      headers["Content-Type"] = "application/json";
    }
    if (state.token && options.auth !== false) {
      headers["Authorization"] = `Bearer ${state.token}`;
    }

    const resp = await fetch(url, { ...options, headers });
    let data = {};
    try {
      data = await resp.json();
    } catch {
      data = { message: `HTTP ${resp.status}` };
    }

    if (data && Array.isArray(data.api_trace)) {
      appendTraces(data.api_trace);
    }

    if (resp.status === 401 && options.auth !== false) {
      showToast("Phiên đăng nhập hết hạn hoặc token không hợp lệ. Vui lòng đăng nhập lại.", "error");
      logout();
      throw new Error(data.detail || "Unauthorized");
    }

    if (!resp.ok) {
      const msg = data.detail || data.message || `Lỗi HTTP ${resp.status}`;
      throw new Error(msg);
    }

    return data;
  }

  // ------------------------------------------------------------------
  // HEALTH & AUTH
  // ------------------------------------------------------------------
  async function refreshHealth() {
    try {
      const data = await apiCall("/workflow/health", { auth: false });
      const services = data.services || {};
      document.querySelectorAll(".health-pill").forEach((pill) => {
        const key = pill.dataset.svc;
        const info = services[key];
        pill.classList.remove("online", "offline");
        if (info && info.online) {
          pill.classList.add("online");
          pill.title = `${info.name}: Online (${info.latency_ms} ms)`;
        } else {
          pill.classList.add("offline");
          pill.title = `${info ? info.name : key}: Offline`;
        }
      });
    } catch {
      // Ignore silent health check errors
    }
  }

  function setAuthenticatedUI(isAuth) {
    const loginSection = document.getElementById("loginSection");
    const workspaceSection = document.getElementById("workspaceSection");
    const userBadge = document.getElementById("userBadge");

    if (isAuth) {
      loginSection.classList.add("hidden");
      workspaceSection.classList.remove("hidden");
      userBadge.classList.remove("hidden");
      const name = (state.user && (state.user.UserName || state.user.username)) || "testuser";
      document.getElementById("userNameLabel").textContent = name;
      document.getElementById("userAvatar").textContent = name.charAt(0);
    } else {
      loginSection.classList.remove("hidden");
      workspaceSection.classList.add("hidden");
      userBadge.classList.add("hidden");
    }
  }

  function logout() {
    state.token = "";
    state.user = null;
    state.cart = [];
    localStorage.removeItem(STORAGE_TOKEN_KEY);
    localStorage.removeItem(STORAGE_USER_KEY);
    setAuthenticatedUI(false);
    renderCart();
  }

  async function handleLogin(e) {
    e.preventDefault();
    const btn = document.getElementById("btnLoginSubmit");
    const userName = document.getElementById("loginUsername").value.trim();
    const password = document.getElementById("loginPassword").value;
    const encodeMode = document.getElementById("loginEncodeMode").value;

    btn.disabled = true;
    btn.textContent = "Đang xác thực qua Auth Service...";
    try {
      const data = await apiCall("/workflow/login", {
        method: "POST",
        auth: false,
        body: JSON.stringify({ userName, password, encode_mode: encodeMode }),
      });
      state.token = data.token;
      state.user = data.user || { UserName: userName };
      localStorage.setItem(STORAGE_TOKEN_KEY, state.token);
      localStorage.setItem(STORAGE_USER_KEY, JSON.stringify(state.user));
      setAuthenticatedUI(true);
      showToast(`Đăng nhập thành công (${encodeMode.toUpperCase()})!`, "success");
      await Promise.all([loadProducts(), loadOrders(), loadStatistics()]);
    } catch (err) {
      showToast(`Đăng nhập thất bại: ${err.message}`, "error");
    } finally {
      btn.disabled = false;
      btn.textContent = "Đăng nhập & Lấy JWT Token";
    }
  }

  // ------------------------------------------------------------------
  // TAB NAVIGATION
  // ------------------------------------------------------------------
  function switchTab(tabId) {
    document.querySelectorAll(".step-tab").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.tab === tabId);
    });
    document.querySelectorAll(".tab-panel").forEach((panel) => {
      panel.classList.toggle("active", panel.id === tabId);
    });

    if (tabId === "tab-shop") loadProducts();
    if (tabId === "tab-orders") loadOrders();
    if (tabId === "tab-reports") loadOrdersForReportTab();
    if (tabId === "tab-stats") loadStatistics();
  }

  // ------------------------------------------------------------------
  // STEP 1 & 2: PRODUCTS & CART & CHECKOUT
  // ------------------------------------------------------------------
  async function loadProducts() {
    const search = document.getElementById("productSearchInput").value.trim();
    const grid = document.getElementById("productsGrid");
    try {
      const qs = search ? `?search=${encodeURIComponent(search)}` : "";
      const data = await apiCall(`/workflow/products${qs}`);
      state.products = data.data || [];
      renderProducts();
    } catch (err) {
      grid.innerHTML = `<div class="empty-state">Không thể tải sản phẩm: ${escapeHtml(err.message)}</div>`;
    }
  }

  function renderProducts() {
    const grid = document.getElementById("productsGrid");
    if (!state.products.length) {
      grid.innerHTML = `<div class="empty-state">Không tìm thấy sản phẩm nào.</div>`;
      return;
    }

    grid.innerHTML = state.products
      .map((p) => {
        const qty = Number(p.quantity || 0);
        let badgeCls = "badge-emerald";
        let badgeLabel = `Còn ${qty} SP`;
        if (qty <= 0) {
          badgeCls = "badge-rose";
          badgeLabel = "Hết hàng";
        } else if (qty <= 5) {
          badgeCls = "badge-amber";
          badgeLabel = `Sắp hết (${qty})`;
        }

        return `
          <div class="product-card">
            <div>
              <div class="product-top">
                <span class="product-id">ID #${p.id}</span>
                <span class="badge ${badgeCls}">${badgeLabel}</span>
              </div>
              <h4 class="product-name">${escapeHtml(p.name)}</h4>
              <p class="product-desc">${escapeHtml(p.description || "Không có mô tả")}</p>
              <div class="product-price">${formatVnd(p.price)}</div>
            </div>
            <div class="product-actions">
              <input type="number" class="qty-input" id="prodQty_${p.id}" value="1" min="1" max="${Math.max(qty, 1)}" ${qty <= 0 ? "disabled" : ""} />
              <button type="button" class="btn btn-primary btn-sm" style="flex:1" data-add-pid="${p.id}" ${qty <= 0 ? "disabled" : ""}>
                + Thêm vào giỏ
              </button>
            </div>
          </div>
        `;
      })
      .join("");

    grid.querySelectorAll("[data-add-pid]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const pid = Number(btn.dataset.addPid);
        const qtyInput = document.getElementById(`prodQty_${pid}`);
        const qty = Math.max(1, Number(qtyInput ? qtyInput.value : 1));
        addToCart(pid, qty);
      });
    });
  }

  function addToCart(productId, quantity) {
    const prod = state.products.find((p) => p.id === productId);
    if (!prod) return;
    const maxQty = Number(prod.quantity || 0);
    if (maxQty <= 0) {
      showToast("Sản phẩm đã hết hàng.", "warning");
      return;
    }

    const existing = state.cart.find((c) => c.product_id === productId);
    if (existing) {
      const nextQty = existing.quantity + quantity;
      if (nextQty > maxQty) {
        showToast(`Kho chỉ còn ${maxQty} sản phẩm '${prod.name}'.`, "warning");
        existing.quantity = maxQty;
      } else {
        existing.quantity = nextQty;
      }
    } else {
      state.cart.push({
        product_id: prod.id,
        name: prod.name,
        price: Number(prod.price),
        max_quantity: maxQty,
        quantity: Math.min(quantity, maxQty),
      });
    }
    renderCart();
    showToast(`Đã thêm '${prod.name}' vào giỏ hàng.`, "success");
  }

  function renderCart() {
    const list = document.getElementById("cartItemsList");
    const countBadge = document.getElementById("cartCountBadge");
    const totalEl = document.getElementById("cartTotalAmount");

    const totalItems = state.cart.reduce((s, c) => s + c.quantity, 0);
    const totalMoney = state.cart.reduce((s, c) => s + c.quantity * c.price, 0);

    countBadge.textContent = `${totalItems} SP`;
    totalEl.textContent = formatVnd(totalMoney);

    if (!state.cart.length) {
      list.innerHTML = `<div class="empty-state-sm">Giỏ hàng đang trống. Hãy chọn sản phẩm bên trái.</div>`;
      return;
    }

    list.innerHTML = state.cart
      .map(
        (item) => `
        <div class="cart-item">
          <div class="cart-item-info">
            <strong title="${escapeHtml(item.name)}">${escapeHtml(item.name)}</strong>
            <small>${formatVnd(item.price)} × ${item.quantity} = <b>${formatVnd(item.price * item.quantity)}</b></small>
          </div>
          <div class="cart-item-controls">
            <button type="button" class="btn-icon" data-cart-dec="${item.product_id}">-</button>
            <span>${item.quantity}</span>
            <button type="button" class="btn-icon" data-cart-inc="${item.product_id}">+</button>
            <button type="button" class="btn-icon" data-cart-del="${item.product_id}" title="Xóa">✕</button>
          </div>
        </div>
      `
      )
      .join("");

    list.querySelectorAll("[data-cart-dec]").forEach((b) =>
      b.addEventListener("click", () => updateCartQty(Number(b.dataset.cartDec), -1))
    );
    list.querySelectorAll("[data-cart-inc]").forEach((b) =>
      b.addEventListener("click", () => updateCartQty(Number(b.dataset.cartInc), 1))
    );
    list.querySelectorAll("[data-cart-del]").forEach((b) =>
      b.addEventListener("click", () => {
        const pid = Number(b.dataset.cartDel);
        state.cart = state.cart.filter((c) => c.product_id !== pid);
        renderCart();
      })
    );
  }

  function updateCartQty(productId, delta) {
    const item = state.cart.find((c) => c.product_id === productId);
    if (!item) return;
    const next = item.quantity + delta;
    if (next <= 0) {
      state.cart = state.cart.filter((c) => c.product_id !== productId);
    } else if (next > item.max_quantity) {
      showToast(`Tồn kho tối đa là ${item.max_quantity}.`, "warning");
      item.quantity = item.max_quantity;
    } else {
      item.quantity = next;
    }
    renderCart();
  }

  async function handleCheckout(e) {
    e.preventDefault();
    if (!state.cart.length) {
      showToast("Vui lòng chọn ít nhất 1 sản phẩm vào giỏ hàng.", "warning");
      return;
    }

    const btn = document.getElementById("btnCheckout");
    const resultBox = document.getElementById("checkoutResultBox");
    const customerName = document.getElementById("customerName").value.trim();
    const customerEmail = document.getElementById("customerEmail").value.trim();

    btn.disabled = true;
    btn.textContent = "Đang tạo đơn hàng & trừ tồn kho...";
    resultBox.classList.add("hidden");

    try {
      const payload = {
        customer_name: customerName,
        customer_email: customerEmail,
        items: state.cart.map((c) => ({
          product_id: c.product_id,
          quantity: c.quantity,
          unit_price: c.price.toFixed(2),
        })),
      };

      const data = await apiCall("/workflow/orders/checkout", {
        method: "POST",
        body: JSON.stringify(payload),
      });

      const order = data.order || {};
      const stockLines = (data.stock_updates || [])
        .map((s) => `<li><b>${escapeHtml(s.product_name)}</b>: Tồn kho ${s.old_quantity} → <b>${s.new_quantity}</b> (đặt ${s.ordered_quantity})</li>`)
        .join("");

      resultBox.innerHTML = `
        <h4>✓ Đã tạo Đơn hàng #${order.id} (${formatVnd(order.total_amount)})</h4>
        <ul>${stockLines}</ul>
        <button type="button" class="btn btn-primary btn-sm" id="btnGoToStep3">
          Sang Bước 3: Thanh toán &amp; Vận chuyển →
        </button>
      `;
      resultBox.classList.remove("hidden");
      document.getElementById("btnGoToStep3").addEventListener("click", () => switchTab("tab-orders"));

      state.cart = [];
      renderCart();
      showToast(`Tạo đơn hàng #${order.id} thành công!`, "success");
      await loadProducts();
    } catch (err) {
      showToast(`Lỗi tạo đơn hàng: ${err.message}`, "error");
    } finally {
      btn.disabled = false;
      btn.textContent = "Tạo đơn hàng & Cập nhật tồn kho";
    }
  }

  async function handleFullPurchase() {
    if (!state.cart.length) {
      showToast("Vui lòng chọn ít nhất 1 sản phẩm vào giỏ hàng.", "warning");
      return;
    }

    const btn = document.getElementById("btnFullPurchase");
    const resultBox = document.getElementById("checkoutResultBox");
    const customerName = document.getElementById("customerName").value.trim();
    const customerEmail = document.getElementById("customerEmail").value.trim();

    if (!customerName || !customerEmail) {
      showToast("Vui lòng nhập tên và email khách hàng.", "warning");
      return;
    }

    btn.disabled = true;
    btn.textContent = "Đang chạy trọn quy trình 5 bước...";
    resultBox.classList.add("hidden");

    try {
      const payload = {
        customer_name: customerName,
        customer_email: customerEmail,
        items: state.cart.map((c) => ({
          product_id: c.product_id,
          quantity: c.quantity,
          unit_price: c.price.toFixed(2),
        })),
        auto_complete: true,
        auto_report: true,
      };

      const data = await apiCall("/workflow/full-purchase", {
        method: "POST",
        body: JSON.stringify(payload),
      });

      const order = data.order || {};
      const rep = data.order_report || {};
      const sum = data.report_summary || {};
      resultBox.innerHTML = `
        <h4>⚡ Hoàn tất trọn quy trình 5 bước (Đơn #${order.id})</h4>
        <ul>
          <li>Trạng thái đơn hàng: <b>${escapeHtml(order.status)}</b> (${formatVnd(order.total_amount)})</li>
          <li>Báo cáo #${rep.id}: Doanh thu <b>${formatVnd(sum.total_revenue)}</b> · Lợi nhuận <b>${formatVnd(sum.total_profit)}</b> (${sum.profit_margin_percent}%)</li>
        </ul>
        <button type="button" class="btn btn-emerald btn-sm" id="btnGoToStep5FromFull">
          Xem ngay Thống kê Bán hàng (Bước 5) →
        </button>
      `;
      resultBox.classList.remove("hidden");
      document.getElementById("btnGoToStep5FromFull").addEventListener("click", () => switchTab("tab-stats"));

      state.cart = [];
      renderCart();
      showToast(`Đã hoàn tất toàn bộ quy trình cho Đơn #${order.id}!`, "success");
      await loadProducts();
    } catch (err) {
      showToast(`Lỗi quy trình tự động: ${err.message}`, "error");
    } finally {
      btn.disabled = false;
      btn.textContent = "⚡ Chạy trọn quy trình 5 bước (Bước 1→5)";
    }
  }

  // ------------------------------------------------------------------
  // STEP 3: ORDERS & STATUS UPDATE
  // ------------------------------------------------------------------
  async function loadOrders() {
    const statusFilter = document.getElementById("orderStatusFilter").value;
    const search = document.getElementById("orderSearchInput").value.trim();
    const list = document.getElementById("ordersList");
    try {
      const params = new URLSearchParams();
      if (statusFilter) params.set("status", statusFilter);
      if (search) params.set("search", search);
      const qs = params.toString() ? `?${params.toString()}` : "";
      const data = await apiCall(`/workflow/orders${qs}`);
      state.orders = data.data || [];
      renderOrders();
    } catch (err) {
      list.innerHTML = `<div class="empty-state">Không thể tải đơn hàng: ${escapeHtml(err.message)}</div>`;
    }
  }

  function statusBadgeHtml(st) {
    if (st === "completed") return `<span class="badge badge-emerald">completed</span>`;
    if (st === "cancelled") return `<span class="badge badge-rose">cancelled</span>`;
    return `<span class="badge badge-amber">${escapeHtml(st || "pending")}</span>`;
  }

  function renderOrders() {
    const list = document.getElementById("ordersList");
    if (!state.orders.length) {
      list.innerHTML = `<div class="empty-state">Chưa có đơn hàng nào khớp bộ lọc.</div>`;
      return;
    }

    list.innerHTML = state.orders
      .map((o) => {
        const itemsHtml = (o.items || [])
          .map(
            (it) =>
              `<span class="item-chip">${escapeHtml(it.product_name)} × <b>${it.quantity}</b> (${formatVnd(it.total_price)})</span>`
          )
          .join("");

        const reportBadge = o.has_report
          ? `<span class="badge badge-indigo">Đã có Báo cáo #${o.report_id}</span>`
          : `<span class="badge badge-slate">Chưa tạo báo cáo</span>`;

        let actionButtons = "";
        if (o.status === "pending") {
          actionButtons = `
            <button type="button" class="btn btn-emerald btn-sm" data-complete-oid="${o.id}">
              ✓ Thanh toán &amp; Hoàn thành (completed)
            </button>
            <button type="button" class="btn btn-danger btn-sm" data-cancel-oid="${o.id}">
              Hủy đơn (cancelled)
            </button>
          `;
        } else if (o.status === "completed" && !o.has_report) {
          actionButtons = `
            <button type="button" class="btn btn-primary btn-sm" data-report-oid="${o.id}">
              Sang Bước 4: Tạo báo cáo →
            </button>
          `;
        } else if (o.has_report) {
          actionButtons = `
            <button type="button" class="btn btn-outline btn-sm" data-view-stats="1">
              Xem Thống kê (Bước 5) →
            </button>
          `;
        }

        return `
          <div class="order-card">
            <div class="order-head">
              <div class="order-title">
                <strong>Đơn hàng #${o.id}</strong>
                ${statusBadgeHtml(o.status)}
                ${reportBadge}
              </div>
              <strong>${formatVnd(o.total_amount)}</strong>
            </div>
            <p class="muted" style="margin-bottom:8px">
              Khách hàng: <b>${escapeHtml(o.customer_name)}</b> (${escapeHtml(o.customer_email)}) · Tạo lúc ${formatDate(o.created_at)}
            </p>
            <div class="order-items-chips">${itemsHtml || "<span class='muted'>Chưa có mặt hàng</span>"}</div>
            <div class="order-foot">
              <span class="muted">Tổng mặt hàng: ${(o.items || []).length}</span>
              <div class="toolbar-inline">${actionButtons}</div>
            </div>
          </div>
        `;
      })
      .join("");

    list.querySelectorAll("[data-complete-oid]").forEach((btn) =>
      btn.addEventListener("click", () => updateOrderStatus(Number(btn.dataset.completeOid), "completed"))
    );
    list.querySelectorAll("[data-cancel-oid]").forEach((btn) =>
      btn.addEventListener("click", () => updateOrderStatus(Number(btn.dataset.cancelOid), "cancelled"))
    );
    list.querySelectorAll("[data-report-oid]").forEach((btn) =>
      btn.addEventListener("click", () => {
        state.preselectReportOrderId = Number(btn.dataset.reportOid);
        switchTab("tab-reports");
      })
    );
    list.querySelectorAll("[data-view-stats]").forEach((btn) =>
      btn.addEventListener("click", () => switchTab("tab-stats"))
    );
  }

  async function updateOrderStatus(orderId, newStatus) {
    const paymentMethod = document.getElementById("paymentMethodSelect").value;
    const shippingProvider = document.getElementById("shippingProviderSelect").value;
    try {
      await apiCall(`/workflow/orders/${orderId}/status`, {
        method: "PUT",
        body: JSON.stringify({
          status: newStatus,
          payment_method: paymentMethod,
          shipping_provider: shippingProvider,
        }),
      });
      showToast(`Đơn hàng #${orderId} đã chuyển sang '${newStatus}'.`, "success");
      await loadOrders();
    } catch (err) {
      showToast(`Lỗi cập nhật đơn hàng: ${err.message}`, "error");
    }
  }

  // ------------------------------------------------------------------
  // STEP 4: CREATE REPORTS
  // ------------------------------------------------------------------
  async function loadOrdersForReportTab() {
    const select = document.getElementById("reportOrderSelect");
    const resultBox = document.getElementById("reportResultBox");
    resultBox.classList.add("hidden");

    try {
      const data = await apiCall("/workflow/orders");
      state.orders = data.data || [];
      const eligible = state.orders.filter((o) => o.status !== "cancelled" && (o.items || []).length > 0);
      if (!eligible.length) {
        select.innerHTML = `<option value="">Không có đơn hàng khả dụng</option>`;
        document.getElementById("reportPreviewSection").classList.add("hidden");
        return;
      }

      // Ưu tiên đơn completed chưa có báo cáo lên đầu
      eligible.sort((a, b) => {
        const aScore = (a.status === "completed" && !a.has_report) ? 0 : 1;
        const bScore = (b.status === "completed" && !b.has_report) ? 0 : 1;
        return aScore - bScore || b.id - a.id;
      });

      const currentVal = select.value;
      select.innerHTML = eligible
        .map((o) => {
          const tag = o.has_report ? " [Đã có báo cáo]" : " [Chưa báo cáo]";
          return `<option value="${o.id}">Đơn #${o.id} - ${escapeHtml(o.customer_name)} (${formatVnd(o.total_amount)}) · ${o.status}${tag}</option>`;
        })
        .join("");

      const desiredVal = state.preselectReportOrderId ? String(state.preselectReportOrderId) : currentVal;
      state.preselectReportOrderId = null;
      if (desiredVal && eligible.some((o) => String(o.id) === desiredVal)) {
        select.value = desiredVal;
      }
      renderSelectedOrderPreview();
    } catch (err) {
      showToast(`Không thể tải đơn hàng: ${err.message}`, "error");
    }
  }

  function renderSelectedOrderPreview() {
    const oid = Number(document.getElementById("reportOrderSelect").value);
    const order = state.orders.find((o) => o.id === oid);
    const preview = document.getElementById("reportPreviewSection");
    const tbody = document.getElementById("reportPreviewBody");

    state.selectedReportOrder = order || null;
    if (!order) {
      preview.classList.add("hidden");
      return;
    }

    const ratio = Math.min(100, Math.max(0, Number(document.getElementById("costRatioInput").value || 70))) / 100;
    tbody.innerHTML = (order.items || [])
      .map((it, idx) => {
        const rev = Number(it.total_price || 0);
        const defaultCost = Math.round(rev * ratio);
        return `
          <tr data-item-idx="${idx}" data-pid="${it.product_id}" data-sold="${it.quantity}" data-rev="${rev}">
            <td>#${it.product_id}</td>
            <td><b>${escapeHtml(it.product_name)}</b></td>
            <td class="text-right">${it.quantity}</td>
            <td class="text-right">${formatVnd(rev)}</td>
            <td class="text-right">
              <input type="number" class="input-sm report-cost-input" value="${defaultCost}" min="0" step="1000" style="text-align:right; width:140px !important" />
            </td>
            <td class="text-right report-row-profit">0 ₫</td>
            <td class="text-right report-row-margin">0%</td>
          </tr>
        `;
      })
      .join("");

    tbody.querySelectorAll(".report-cost-input").forEach((inp) => {
      inp.addEventListener("input", recalculateReportPreviewTotals);
    });

    preview.classList.remove("hidden");
    recalculateReportPreviewTotals();
  }

  function recalculateReportPreviewTotals() {
    let totalRev = 0;
    let totalCost = 0;
    document.querySelectorAll("#reportPreviewBody tr").forEach((tr) => {
      const rev = Number(tr.dataset.rev || 0);
      const costInput = tr.querySelector(".report-cost-input");
      const cost = Number(costInput ? costInput.value : 0);
      const profit = rev - cost;
      const margin = rev > 0 ? ((profit / rev) * 100).toFixed(1) : "0.0";

      totalRev += rev;
      totalCost += cost;
      tr.querySelector(".report-row-profit").textContent = formatVnd(profit);
      tr.querySelector(".report-row-margin").textContent = `${margin}%`;
    });

    const totalProfit = totalRev - totalCost;
    const totalMargin = totalRev > 0 ? ((totalProfit / totalRev) * 100).toFixed(1) : "0.0";
    document.getElementById("previewTotalRev").textContent = formatVnd(totalRev);
    document.getElementById("previewTotalCost").textContent = formatVnd(totalCost);
    document.getElementById("previewTotalProfit").textContent = formatVnd(totalProfit);
    document.getElementById("previewMargin").textContent = `${totalMargin}%`;
  }

  async function handleCreateReports() {
    if (!state.selectedReportOrder) return;
    const orderId = state.selectedReportOrder.id;
    const allowDuplicate = document.getElementById("allowDuplicateReport").checked;
    const btn = document.getElementById("btnCreateReports");
    const resultBox = document.getElementById("reportResultBox");

    const items = [];
    document.querySelectorAll("#reportPreviewBody tr").forEach((tr) => {
      const pid = Number(tr.dataset.pid);
      const sold = Number(tr.dataset.sold);
      const rev = Number(tr.dataset.rev);
      const cost = Number(tr.querySelector(".report-cost-input").value || 0);
      items.push({
        product_id: pid,
        total_sold: sold,
        revenue: rev.toFixed(2),
        cost: cost.toFixed(2),
      });
    });

    btn.disabled = true;
    btn.textContent = "Đang gọi Reporting Service...";
    resultBox.classList.add("hidden");

    try {
      const data = await apiCall(`/workflow/orders/${orderId}/reports`, {
        method: "POST",
        body: JSON.stringify({
          items,
          allow_duplicate: allowDuplicate,
        }),
      });

      const rep = data.order_report || {};
      const sum = data.summary || {};
      resultBox.innerHTML = `
        <h4>✓ Đã tạo Báo cáo Đơn hàng #${rep.id} (Cho Đơn #${orderId})</h4>
        <ul>
          <li>Doanh thu: <b>${formatVnd(sum.total_revenue)}</b> · Chi phí: <b>${formatVnd(sum.total_cost)}</b></li>
          <li>Lợi nhuận: <b>${formatVnd(sum.total_profit)}</b> (Biên lợi nhuận ${sum.profit_margin_percent}%)</li>
          <li>Số báo cáo sản phẩm đã tạo: <b>${(data.product_reports || []).length}</b></li>
        </ul>
        <button type="button" class="btn btn-primary btn-sm" id="btnGoToStep5">
          Sang Bước 5: Xem Thống kê Bán hàng →
        </button>
      `;
      resultBox.classList.remove("hidden");
      document.getElementById("btnGoToStep5").addEventListener("click", () => switchTab("tab-stats"));
      showToast(`Đã tạo báo cáo cho đơn hàng #${orderId}!`, "success");
    } catch (err) {
      showToast(`Lỗi tạo báo cáo: ${err.message}`, "error");
    } finally {
      btn.disabled = false;
      btn.textContent = "Tạo Báo cáo Đơn hàng & Sản phẩm";
    }
  }

  // ------------------------------------------------------------------
  // STEP 5: STATISTICS DASHBOARD
  // ------------------------------------------------------------------
  async function loadStatistics() {
    try {
      const data = await apiCall("/workflow/statistics");
      const kpi = data.kpi || {};
      document.getElementById("kpiRevenue").textContent = formatVnd(kpi.total_revenue);
      document.getElementById("kpiCost").textContent = formatVnd(kpi.total_cost);
      document.getElementById("kpiProfit").textContent = formatVnd(kpi.total_profit);
      document.getElementById("kpiMargin").textContent = `Biên lợi nhuận: ${kpi.profit_margin_percent || 0}%`;
      document.getElementById("kpiUnitsSold").textContent = kpi.total_units_sold || 0;
      document.getElementById("kpiOrderReportsCount").textContent = `${kpi.total_order_reports || 0} báo cáo đơn hàng`;
      document.getElementById("kpiProductReportsCount").textContent = `${kpi.total_product_reports || 0} dòng báo cáo SP`;

      renderProductChart(data.product_summary || []);
      renderOrderReportsTable(data.order_reports || []);
      renderProductReportsTable(data.product_reports || []);
    } catch (err) {
      showToast(`Không thể tải thống kê: ${err.message}`, "error");
    }
  }

  function renderProductChart(summaryList) {
    const container = document.getElementById("productChartContainer");
    if (!summaryList.length) {
      container.innerHTML = `<div class="empty-state-sm">Chưa có dữ liệu thống kê sản phẩm.</div>`;
      return;
    }

    const maxRev = Math.max(...summaryList.map((s) => Number(s.total_revenue || 0)), 1);
    container.innerHTML = summaryList
      .map((s) => {
        const rev = Number(s.total_revenue || 0);
        const cost = Number(s.total_cost || 0);
        const profit = Math.max(0, Number(s.total_profit || 0));
        const scale = (rev / maxRev) * 100;
        const costPct = rev > 0 ? ((cost / rev) * scale).toFixed(1) : 0;
        const profitPct = rev > 0 ? ((profit / rev) * scale).toFixed(1) : 0;

        return `
          <div class="chart-row">
            <div class="chart-row-head">
              <span><strong>${escapeHtml(s.product_name)}</strong> (Đã bán: ${s.total_sold})</span>
              <span>Doanh thu: <b>${formatVnd(rev)}</b> · Lợi nhuận: <b class="text-emerald">${formatVnd(s.total_profit)}</b> (${s.profit_margin_percent}%)</span>
            </div>
            <div class="chart-track">
              <div class="bar-cost" style="width:${costPct}%" title="Chi phí: ${formatVnd(cost)}"></div>
              <div class="bar-profit" style="width:${profitPct}%" title="Lợi nhuận: ${formatVnd(s.total_profit)}"></div>
            </div>
          </div>
        `;
      })
      .join("");
  }

  function renderOrderReportsTable(reports) {
    const tbody = document.getElementById("orderReportsBody");
    if (!reports.length) {
      tbody.innerHTML = `<tr><td colspan="7" class="empty-state-sm">Chưa có báo cáo đơn hàng.</td></tr>`;
      return;
    }
    tbody.innerHTML = reports
      .map(
        (r) => `
        <tr>
          <td>#${r.id}</td>
          <td>Đơn #${r.order_id}</td>
          <td>${escapeHtml(r.customer_name || "—")}</td>
          <td class="text-right">${formatVnd(r.total_revenue)}</td>
          <td class="text-right">${formatVnd(r.total_cost)}</td>
          <td class="text-right text-emerald"><b>${formatVnd(r.total_profit)}</b></td>
          <td><button type="button" class="btn btn-outline btn-xs" data-or-detail="${r.id}">Chi tiết</button></td>
        </tr>
      `
      )
      .join("");

    tbody.querySelectorAll("[data-or-detail]").forEach((btn) =>
      btn.addEventListener("click", () => openOrderReportDetail(Number(btn.dataset.orDetail)))
    );
  }

  function renderProductReportsTable(reports) {
    const tbody = document.getElementById("productReportsBody");
    if (!reports.length) {
      tbody.innerHTML = `<tr><td colspan="7" class="empty-state-sm">Chưa có báo cáo sản phẩm.</td></tr>`;
      return;
    }
    tbody.innerHTML = reports
      .map(
        (r) => `
        <tr>
          <td>#${r.id}</td>
          <td><b>${escapeHtml(r.product_name || `SP #${r.product_id}`)}</b></td>
          <td class="text-right">${r.total_sold}</td>
          <td class="text-right">${formatVnd(r.revenue)}</td>
          <td class="text-right">${formatVnd(r.cost)}</td>
          <td class="text-right text-emerald"><b>${formatVnd(r.profit)}</b></td>
          <td><button type="button" class="btn btn-outline btn-xs" data-pr-detail="${r.id}">Chi tiết</button></td>
        </tr>
      `
      )
      .join("");

    tbody.querySelectorAll("[data-pr-detail]").forEach((btn) =>
      btn.addEventListener("click", () => openProductReportDetail(Number(btn.dataset.prDetail)))
    );
  }

  async function openOrderReportDetail(reportId) {
    try {
      const resp = await apiCall(`/workflow/statistics/orders/${reportId}`);
      const d = resp.data || {};
      const orderInfo = resp.order_info || {};
      const children = (d.product_reports || [])
        .map(
          (pr) => `<li>SP #${pr.product_id}: SL ${pr.total_sold} · Doanh thu ${formatVnd(pr.revenue)} · Chi phí ${formatVnd(pr.cost)} · Lợi nhuận <b>${formatVnd(pr.profit)}</b></li>`
        )
        .join("");

      showModal(
        `Chi tiết Báo cáo Đơn hàng #${d.id} (GET /reports/orders/${d.id})`,
        `
          <p><strong>Đơn hàng gốc:</strong> #${d.order_id} ${orderInfo.customer_name ? `— ${escapeHtml(orderInfo.customer_name)}` : ""}</p>
          <p><strong>Tổng doanh thu:</strong> ${formatVnd(d.total_revenue)} · <strong>Chi phí:</strong> ${formatVnd(d.total_cost)} · <strong>Lợi nhuận:</strong> <span class="text-emerald">${formatVnd(d.total_profit)}</span></p>
          <p><strong>Các báo cáo sản phẩm liên kết:</strong></p>
          <ul>${children || "<li>Không có báo cáo sản phẩm con</li>"}</ul>
          <pre class="trace-json">${escapeHtml(JSON.stringify(d, null, 2))}</pre>
        `
      );
    } catch (err) {
      showToast(`Lỗi tải chi tiết báo cáo: ${err.message}`, "error");
    }
  }

  async function openProductReportDetail(reportId) {
    try {
      const resp = await apiCall(`/workflow/statistics/products/${reportId}`);
      const d = resp.data || {};
      const pInfo = resp.product_info || {};
      showModal(
        `Chi tiết Báo cáo Sản phẩm #${d.id} (GET /reports/products/${d.id})`,
        `
          <p><strong>Sản phẩm:</strong> ${escapeHtml(pInfo.name || `SP #${d.product_id}`)} (Tồn kho hiện tại: ${pInfo.quantity ?? "—"})</p>
          <p><strong>Số lượng bán:</strong> ${d.total_sold} · <strong>Doanh thu:</strong> ${formatVnd(d.revenue)} · <strong>Chi phí:</strong> ${formatVnd(d.cost)} · <strong>Lợi nhuận:</strong> <span class="text-emerald">${formatVnd(d.profit)}</span></p>
          <pre class="trace-json">${escapeHtml(JSON.stringify(d, null, 2))}</pre>
        `
      );
    } catch (err) {
      showToast(`Lỗi tải chi tiết báo cáo sản phẩm: ${err.message}`, "error");
    }
  }

  function showModal(title, bodyHtml) {
    document.getElementById("modalTitle").textContent = title;
    document.getElementById("modalBody").innerHTML = bodyHtml;
    document.getElementById("detailModal").classList.remove("hidden");
  }

  function closeModal() {
    document.getElementById("detailModal").classList.add("hidden");
  }

  // ------------------------------------------------------------------
  // LIVE TRACE DRAWER
  // ------------------------------------------------------------------
  function renderTraces() {
    const body = document.getElementById("traceBody");
    const badge = document.getElementById("traceCountBadge");
    badge.textContent = `${state.traces.length} lời gọi`;

    if (!state.traces.length) {
      body.innerHTML = `<div class="empty-state-sm">Chưa có nhật ký gọi API liên dịch vụ.</div>`;
      return;
    }

    body.innerHTML = state.traces
      .map((t) => {
        const statusCls = t.ok ? "badge-emerald" : "badge-rose";
        const payloadObj = {
          request_params: t.params,
          request_body: t.request_body,
          response_body: t.response_body,
        };
        return `
          <div class="trace-item">
            <div class="trace-item-top">
              <div class="trace-left">
                <span class="badge ${statusCls}">${t.status_code}</span>
                <span class="method-badge">${escapeHtml(t.method)}</span>
                <strong>${escapeHtml(t.service)}</strong>
                <span class="trace-url">${escapeHtml(t.url)}</span>
              </div>
              <div class="trace-left">
                <span class="muted">${escapeHtml(t.step)}</span>
                <span class="badge badge-slate">${t.duration_ms} ms</span>
              </div>
            </div>
            <details style="margin-top:6px">
              <summary style="cursor:pointer; color:#475569">${escapeHtml(t.summary || "Xem payload JSON")}</summary>
              <pre class="trace-json">${escapeHtml(JSON.stringify(payloadObj, null, 2))}</pre>
            </details>
          </div>
        `;
      })
      .join("");
  }

  // ------------------------------------------------------------------
  // INIT
  // ------------------------------------------------------------------
  function bindEvents() {
    document.getElementById("btnRefreshHealth").addEventListener("click", refreshHealth);
    document.getElementById("loginForm").addEventListener("submit", handleLogin);
    document.getElementById("btnLogout").addEventListener("click", logout);

    document.querySelectorAll(".step-tab").forEach((tab) => {
      tab.addEventListener("click", () => switchTab(tab.dataset.tab));
    });

    document.getElementById("btnReloadProducts").addEventListener("click", loadProducts);
    document.getElementById("productSearchInput").addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        loadProducts();
      }
    });

    document.getElementById("checkoutForm").addEventListener("submit", handleCheckout);
    document.getElementById("btnFullPurchase").addEventListener("click", handleFullPurchase);

    document.getElementById("btnReloadOrders").addEventListener("click", loadOrders);
    document.getElementById("orderStatusFilter").addEventListener("change", loadOrders);
    document.getElementById("orderSearchInput").addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        loadOrders();
      }
    });

    document.getElementById("btnReloadReportTab").addEventListener("click", loadOrdersForReportTab);
    document.getElementById("reportOrderSelect").addEventListener("change", renderSelectedOrderPreview);
    document.getElementById("btnApplyCostRatio").addEventListener("click", renderSelectedOrderPreview);
    document.getElementById("btnCreateReports").addEventListener("click", handleCreateReports);

    document.getElementById("btnReloadStats").addEventListener("click", loadStatistics);

    document.getElementById("btnToggleTrace").addEventListener("click", () => {
      state.traceCollapsed = !state.traceCollapsed;
      document.getElementById("traceBody").classList.toggle("hidden", state.traceCollapsed);
      document.getElementById("btnToggleTrace").textContent = state.traceCollapsed ? "▶" : "▼";
    });
    document.getElementById("btnClearTrace").addEventListener("click", () => {
      state.traces = [];
      renderTraces();
    });

    document.getElementById("btnCloseModal").addEventListener("click", closeModal);
    document.getElementById("modalBackdrop").addEventListener("click", closeModal);
  }

  document.addEventListener("DOMContentLoaded", async () => {
    bindEvents();
    refreshHealth();
    setInterval(refreshHealth, 15000);

    if (state.token) {
      setAuthenticatedUI(true);
      try {
        await Promise.all([loadProducts(), loadOrders(), loadStatistics()]);
      } catch {
        // 401 handled inside apiCall
      }
    } else {
      setAuthenticatedUI(false);
    }
  });
})();
