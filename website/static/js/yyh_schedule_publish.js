/* ═══════════════════════════════════════════════════════════════════════════
   应援会行程发布台 / YYH Schedule Publisher
   待发布文案、逐条证据、固定账号发送与定时发送
   ═══════════════════════════════════════════════════════════════════════════*/
(function () {
    "use strict";

    var BOOT = window.YYH_SCHEDULE_PUBLISH_BOOT || {};
    var API_ROOT = "/api/yyh/schedule-publish";
    var $ = function (id) { return document.getElementById(id); };
    var S = {
        verified: false,
        enabled: Boolean(BOOT.enabled),
        node: BOOT.node || "",
        draft: null,
        entries: [],
        counts: null,
        status: null,
        jobs: [],
        history: [],
        mode: "now",
        sending: false,
        composerDirty: false,
        loading: false,
        jobTimer: null,
        historyTimer: null,
        lastDraftSha: ""
    };

    function track(eventType, data) {
        try {
            if (window._trackEvent) {
                window._trackEvent(eventType, Object.assign({ area: "yyh_schedule_publish" }, data || {}));
            }
        } catch (error) { /* tracking is best effort */ }
    }

    function escapeHtml(value) {
        return String(value == null ? "" : value)
            .replace(/&/g, "&amp;")
            .replace(/</g, "&lt;")
            .replace(/>/g, "&gt;")
            .replace(/"/g, "&quot;")
            .replace(/'/g, "&#39;");
    }

    function safeUrl(value) {
        var url = String(value || "").trim();
        return /^https?:\/\//i.test(url) ? url : "";
    }

    function toast(message, kind) {
        var el = $("toast");
        if (!el) return;
        el.textContent = String(message || "");
        el.className = "rm-toast" + (kind === "error" ? " is-error" : kind === "success" ? " is-success" : "");
        el.hidden = false;
        clearTimeout(el._timer);
        el._timer = setTimeout(function () { el.hidden = true; }, kind === "error" ? 5200 : 3200);
    }

    function showError(el, message) {
        if (!el) return;
        el.textContent = String(message || "");
        el.hidden = !message;
    }

    function formatDateTime(value) {
        if (!value) return "";
        var date = new Date(value);
        if (isNaN(date.getTime())) return String(value);
        return date.getFullYear() + "-" + String(date.getMonth() + 1).padStart(2, "0") + "-" +
            String(date.getDate()).padStart(2, "0") + " " +
            String(date.getHours()).padStart(2, "0") + ":" +
            String(date.getMinutes()).padStart(2, "0");
    }

    function localInputValue(date) {
        return date.getFullYear() + "-" + String(date.getMonth() + 1).padStart(2, "0") + "-" +
            String(date.getDate()).padStart(2, "0") + "T" +
            String(date.getHours()).padStart(2, "0") + ":" +
            String(date.getMinutes()).padStart(2, "0");
    }

    function toShanghaiIso(value) {
        var text = String(value || "").trim();
        if (!text) return "";
        if (/[zZ]$|[+-]\d{2}:\d{2}$/.test(text)) return text;
        if (text.length === 16) text += ":00";
        return text + "+08:00";
    }

    // ── API ────────────────────────────────────────────────────────────────
    function api(path, options) {
        options = options || {};
        var init = {
            method: options.method || "GET",
            credentials: "same-origin",
            cache: "no-store",
            headers: Object.assign({}, options.headers || {})
        };
        if (options.body !== undefined) {
            init.headers["Content-Type"] = "application/json";
            init.body = JSON.stringify(options.body);
        }
        return fetch(API_ROOT + path, init).then(function (response) {
            return response.json().catch(function () { return {}; }).then(function (data) {
                if (response.status === 401) {
                    showLogin("登录已失效，请重新输入密码");
                    throw new Error("登录已失效，请重新输入密码");
                }
                if (!response.ok) {
                    throw new Error((data && data.detail) || ("HTTP " + response.status));
                }
                return data;
            });
        });
    }

    // ── Login ──────────────────────────────────────────────────────────────
    function showLogin(message) {
        S.verified = false;
        $("app").hidden = true;
        $("loginOverlay").hidden = false;
        $("loginPassword").value = "";
        showError($("loginError"), message || "");
        setTimeout(function () { $("loginPassword").focus(); }, 30);
    }

    function showApp() {
        S.verified = true;
        $("loginOverlay").hidden = true;
        $("app").hidden = false;
    }

    function logoutPage() {
        api("/logout", { method: "POST", body: {} }).finally(function () {
            showLogin("");
        });
    }

    function boot() {
        $("nodeLabel").textContent = S.node ? ("节点 " + S.node) : "";
        if (!S.enabled) {
            $("loginForm").querySelector("button[type=submit]").disabled = true;
            showError($("loginError"), "行程发布台未启用：请检查 SCHEDULE_PUBLISH_PASSWORD / SCHEDULE_PUBLISH_ENABLED。");
            return;
        }
        api("/verify").then(function (data) {
            if (data && data.node) {
                S.node = data.node;
                $("nodeLabel").textContent = "节点 " + data.node;
            }
            showApp();
            loadAll();
        }).catch(function () {
            showLogin("");
        });
    }

    function loadAll() {
        loadDraft().finally(function () {
            loadStatus();
        });
        loadJobs();
        loadHistory();
    }

    // ── Draft ──────────────────────────────────────────────────────────────
    function loadDraft() {
        return api("/draft").then(function (data) {
            S.draft = data.draft || {};
            S.entries = Array.isArray(data.entries) ? data.entries : [];
            S.counts = data.counts || {};
            renderDraft(data);
            renderEvidence();
            renderLastSent(data.last_sent || {});
            renderBanner(data.warnings || []);
            if (!S.composerDirty) {
                $("messageInput").value = S.draft.text || "";
            }
            updateCharCount();
            updateSendButtons();
            if (S.lastDraftSha && S.draft.sha256 && S.lastDraftSha !== S.draft.sha256 &&
                $("messageInput").value.trim() && $("messageInput").value.trim() !== S.draft.text.trim()) {
                showBanner("发布稿已更新。发送框里仍是旧内容，点击“填入发送框”可替换。");
            }
            S.lastDraftSha = S.draft.sha256 || "";
        }).catch(function (error) {
            $("draftText").textContent = "发布稿读取失败：" + error.message;
            $("draftBadge").textContent = "读取失败";
            $("draftBadge").className = "sp-badge is-bad";
        });
    }

    function renderDraft(data) {
        var draft = data.draft || {};
        $("draftText").textContent = draft.text || "";
        var generated = draft.generated_at ? formatDateTime(draft.generated_at) : "未知";
        $("draftMeta").innerHTML =
            "<span>生成：<strong>" + escapeHtml(generated) + "</strong></span>" +
            "<span>未来行程：<strong>" + escapeHtml(data.counts && data.counts.future_rows || 0) + "</strong></span>" +
            "<span>文案：<strong>" + escapeHtml(draft.chars || 0) + "</strong> 字</span>" +
            "<span>来源：<strong>" + escapeHtml(draft.source === "json" ? "发布稿 JSON" : "生成器状态") + "</strong></span>";
        var badge = $("draftBadge");
        if (draft.over_limit) {
            badge.textContent = "超过 300 字提示阈值";
            badge.className = "sp-badge is-warn";
        } else if (data.last_sent && data.last_sent.state === "sent") {
            badge.textContent = "已发送当前文案";
            badge.className = "sp-badge is-ok";
        } else {
            badge.textContent = "待发送";
            badge.className = "sp-badge is-warn";
        }
    }

    function renderBanner(warnings) {
        var list = Array.isArray(warnings) ? warnings.filter(Boolean) : [];
        var el = $("banner");
        if (!list.length) {
            el.hidden = true;
            el.textContent = "";
            return;
        }
        el.innerHTML = list.map(function (item) {
            return "<div>• " + escapeHtml(item) + "</div>";
        }).join("");
        el.hidden = false;
    }

    function showBanner(message) {
        var el = $("banner");
        el.innerHTML = "<div>• " + escapeHtml(message) + "</div>";
        el.hidden = false;
    }

    function fillComposer() {
        if (!S.draft || !S.draft.text) {
            toast("发布稿还没有读取成功", "error");
            return;
        }
        $("messageInput").value = S.draft.text;
        S.composerDirty = false;
        updateCharCount();
        updateSendButtons();
        $("messageInput").focus();
        toast("已填入发送框", "success");
        track("fill_composer", { length: S.draft.text.length });
    }

    function copyText(text, label) {
        var value = String(text || "");
        if (!value) {
            toast("没有可复制的内容", "error");
            return;
        }
        function done() {
            toast((label || "内容") + "已复制", "success");
            track("copy", { label: label || "text", length: value.length });
        }
        if (navigator.clipboard && navigator.clipboard.writeText) {
            navigator.clipboard.writeText(value).then(done).catch(function () {
                fallbackCopy(value);
                done();
            });
            return;
        }
        fallbackCopy(value);
        done();
    }

    function fallbackCopy(text) {
        var area = document.createElement("textarea");
        area.value = text;
        area.setAttribute("readonly", "");
        area.style.position = "fixed";
        area.style.left = "-9999px";
        document.body.appendChild(area);
        area.select();
        try { document.execCommand("copy"); } catch (error) { /* ignore */ }
        document.body.removeChild(area);
    }

    // ── Evidence ───────────────────────────────────────────────────────────
    function renderEvidence() {
        var container = $("evidenceList");
        $("evidenceCount").textContent = (S.entries.length || 0) + " 条";
        if (!S.entries.length) {
            container.innerHTML = '<div class="sp-empty">当前没有未来行程。</div>';
            return;
        }
        container.innerHTML = S.entries.map(function (item) {
            var title = item.display_name || item.name || "未命名行程";
            var subParts = [];
            if (item.time) subParts.push(item.time);
            if (item.weekday) subParts.push("周" + item.weekday);
            if (item.type) subParts.push(item.type);
            if (item.location) subParts.push(item.location);
            if (item.show_no) subParts.push("第 " + item.show_no + " 场");
            var badges = (item.badges || []).map(function (badge) {
                var cls = "sp-badge";
                if (badge === "官方链接" || badge === "口袋消息" || badge === "图片") cls += " is-ok";
                if (badge === "仅备注") cls += " is-warn";
                return '<span class="' + cls + '">' + escapeHtml(badge) + "</span>";
            }).join("");
            if (item.draft_match) badges += '<span class="sp-badge is-ok">发布稿中</span>';

            var links = (item.links || []).map(function (link) {
                var url = safeUrl(link.url);
                if (!url) return "";
                return '<a href="' + escapeHtml(url) + '" target="_blank" rel="noopener noreferrer">' +
                    '<i class="fas fa-arrow-up-right-from-square"></i>' +
                    escapeHtml(link.label || "链接") + " · " + escapeHtml(url) + "</a>";
            }).join("");
            var roomMessages = (item.room_messages || []).map(function (message) {
                var meta = [];
                if (message.time) meta.push(message.time);
                if (message.sender_name) meta.push(message.sender_name);
                if (message.room_label) meta.push(message.room_label);
                var html = '<div class="sp-quote"><div class="sp-quote-meta">' +
                    meta.map(escapeHtml).join(" · ") + "</div>" +
                    '<div>' + escapeHtml(message.text || "[" + (message.type || "消息") + "]") + "</div>";
                if (message.image_url) {
                    html += '<a href="' + escapeHtml(message.image_url) + '" target="_blank" rel="noopener noreferrer">' +
                        '<img class="sp-quote-image" loading="lazy" src="' + escapeHtml(message.image_url) + '" alt="口袋消息图片"></a>';
                }
                return html + "</div>";
            }).join("");
            var images = (item.images || []).map(function (url) {
                var safe = safeUrl(url) || String(url || "");
                if (!safe) return "";
                return '<a href="' + escapeHtml(safe) + '" target="_blank" rel="noopener noreferrer">' +
                    '<img loading="lazy" src="' + escapeHtml(safe) + '" alt="行程图片"></a>';
            }).join("");
            var missing = (item.missing_message_ids || []).length
                ? '<div class="sp-missing">房间消息 ID 未在本地归档中找到：' +
                    escapeHtml((item.missing_message_ids || []).join("、")) + "</div>"
                : "";
            var remark = item.remark
                ? '<details class="sp-remark"><summary>备注与来源说明</summary><div>' + escapeHtml(item.remark) + "</div></details>"
                : "";
            var description = item.description
                ? '<details class="sp-remark"><summary>CSV 描述</summary><div>' + escapeHtml(item.description) + "</div></details>"
                : "";
            var draftLine = item.draft_line
                ? '<div class="sp-evidence-sub">发布稿：' + escapeHtml(item.draft_line) + "</div>"
                : "";

            return '<article class="sp-evidence' + (item.draft_match ? " is-draft" : "") + '">' +
                '<div class="sp-evidence-head"><div>' +
                '<div class="sp-evidence-title">' +
                '<span class="sp-date-pill">' + escapeHtml(item.date || "") + "</span>" +
                "<strong>" + escapeHtml(title) + "</strong></div>" +
                '<div class="sp-evidence-sub">' + subParts.map(escapeHtml).join(" · ") + "</div>" +
                draftLine +
                '<div class="sp-badge-row">' + badges + "</div>" +
                "</div></div>" +
                (links ? '<div class="sp-evidence-block"><h4>官方链接</h4><div class="sp-link-list">' + links + "</div></div>" : "") +
                (roomMessages ? '<div class="sp-evidence-block"><h4>口袋消息</h4>' + roomMessages + "</div>" : "") +
                (images ? '<div class="sp-evidence-block"><h4>图片</h4><div class="sp-image-grid">' + images + "</div></div>" : "") +
                missing + remark + description +
                "</article>";
        }).join("");
    }

    // ── Target / account / last sent ───────────────────────────────────────
    function renderTarget(target) {
        if (!target) return;
        $("targetCard").innerHTML =
            "<div><strong>" + escapeHtml(target.room_name || "陈嘉仪公开房间") + "</strong> " +
            '<span>· ' + escapeHtml(target.room_label || "公开房间") + "</span></div>" +
            '<div><span>发送账号：</span><strong>' + escapeHtml(target.account_name || "") +
            "（" + escapeHtml(target.account_id || "") + "）</strong></div>" +
            '<div><span>频道：</span><strong>' + escapeHtml(target.channel_id || "") + "</strong>" +
            '<span> / server </span><strong>' + escapeHtml(target.server_id || "") + "</strong></div>";
    }

    function loadStatus() {
        return api("/status").then(function (data) {
            S.status = data;
            renderTarget(data.target || {});
            renderAccount();
            renderSendState(data.last_sent || {});
            $("nodeLabel").textContent = "节点 " + (data.node || S.node) +
                " · 发送通道 " + (data.relay === "local" ? "本机" : "腾讯云");
        }).catch(function (error) {
            $("accountCard").innerHTML = '<div class="sp-account-warn">账号状态读取失败：' + escapeHtml(error.message) + "</div>";
        });
    }

    function renderAccount(probeResult) {
        var account = S.status && S.status.account;
        var el = $("accountCard");
        if (!account) {
            $("sendBadge").textContent = "账号未就绪";
            $("sendBadge").className = "sp-badge is-bad";
            el.innerHTML =
                '<div class="sp-account-name">未找到个人号 ' + escapeHtml(BOOT.accountId || "174063630") + "</div>" +
                '<div class="sp-account-warn">请维护者确认该账号已在口袋48登录，并在账号库中标记为 personal；本页不提供账号切换或 Messenger 入口。</div>';
            return;
        }
        var badge = $("sendBadge");
        if (!account.personal) {
            badge.textContent = "账号不是个人号";
            badge.className = "sp-badge is-bad";
        } else if (account.in_pool) {
            badge.textContent = "账号在自动化池";
            badge.className = "sp-badge is-bad";
        } else if (probeResult && probeResult.valid) {
            badge.textContent = "账号可用";
            badge.className = "sp-badge is-ok";
        } else {
            badge.textContent = "待检查";
            badge.className = "sp-badge is-warn";
        }
        var probeText = probeResult
            ? (probeResult.valid ? "Token 检查通过" : "Token 检查失败：" + (probeResult.message || "请维护者重新登录"))
            : "";
        el.innerHTML =
            '<div class="sp-account-row"><span class="sp-account-name">' +
            escapeHtml(account.nickname || BOOT.accountName || "") + " · " + escapeHtml(account.id) +
            '</span><button id="probeBtn" class="rm-btn rm-btn-small" type="button">检查账号</button></div>' +
            '<div class="sp-account-meta">personal=' + (account.personal ? "是" : "否") +
            " · 账号池=" + (account.in_pool ? "是" : "否") +
            " · Token " + (account.has_token ? "在库" : "缺失") +
            (account.updated_at ? " · 更新 " + escapeHtml(formatDateTime(account.updated_at)) : "") + "</div>" +
            (probeText ? '<div class="sp-account-meta">' + escapeHtml(probeText) + "</div>" : "") +
            (account.in_pool ? '<div class="sp-account-warn">该账号在自动化账号池中，禁止用于本页发送；请先从账号池移出。</div>' : "");
        var probeBtn = $("probeBtn");
        if (probeBtn) {
            probeBtn.addEventListener("click", probeAccount);
        }
    }

    function probeAccount() {
        var button = $("probeBtn");
        if (button) {
            button.disabled = true;
            button.textContent = "检查中…";
        }
        api("/probe", { method: "POST", body: {} }).then(function (data) {
            renderAccount(data);
            if (data.valid) {
                toast("账号 Token 检查通过", "success");
            } else {
                toast("账号 Token 检查失败：" + (data.message || "请维护者重新登录"), "error");
            }
        }).catch(function (error) {
            toast("账号检查失败：" + error.message, "error");
            renderAccount();
        });
    }

    function renderLastSent(lastSent) {
        if (!lastSent || !lastSent.state) return;
        var el = $("sendState");
        if (lastSent.state === "never") {
            el.innerHTML = "<strong>本页尚无发送记录。</strong> 核对证据后可直接发送当前发布稿。";
        } else if (lastSent.state === "sent") {
            el.innerHTML = "<strong>当前文案已发送</strong> · " + escapeHtml(formatDateTime(lastSent.at)) +
                " · " + escapeHtml(lastSent.text_length || 0) + " 字";
        } else {
            el.innerHTML = "<strong>上次发送的文案与当前发布稿不同</strong> · " +
                escapeHtml(formatDateTime(lastSent.at)) + " · 当前发布稿尚未发送";
        }
        var badge = $("draftBadge");
        if (badge && S.draft && !S.draft.over_limit) {
            if (lastSent.state === "sent") {
                badge.textContent = "已发送当前文案";
                badge.className = "sp-badge is-ok";
            } else if (lastSent.state === "pending" && badge.textContent === "已发送当前文案") {
                badge.textContent = "待发送";
                badge.className = "sp-badge is-warn";
            }
        }
    }

    function renderSendState(lastSent) {
        renderLastSent(lastSent);
    }

    // ── Jobs ───────────────────────────────────────────────────────────────
    function loadJobs() {
        return api("/jobs").then(function (data) {
            S.jobs = Array.isArray(data.jobs) ? data.jobs : [];
            renderJobs();
        }).catch(function () {
            $("jobList").innerHTML = '<div class="sp-empty-small">定时任务读取失败</div>';
        });
    }

    function renderJobs() {
        var list = S.jobs || [];
        if (!list.length) {
            $("jobList").innerHTML = '<div class="sp-empty-small">暂无定时任务</div>';
            return;
        }
        $("jobList").innerHTML = list.map(function (job) {
            var statusLabel = {
                scheduled: "等待中",
                sending: "发送中",
                sent: "已发送",
                failed: "失败",
                cancelled: "已取消",
                unknown: "结果未知"
            }[job.status] || job.status;
            var cls = "sp-job-status";
            if (job.status === "sent") cls += " is-sent";
            if (job.status === "failed" || job.status === "unknown") cls += " is-failed";
            if (job.status === "scheduled" || job.status === "sending") cls += " is-scheduled";
            var cancel = job.status === "scheduled"
                ? '<button class="rm-btn rm-btn-small rm-btn-ghost" data-cancel-job="' + escapeHtml(job.id) + '" type="button">取消</button>'
                : "";
            return '<div class="sp-job">' +
                '<div class="sp-job-head"><span>' + escapeHtml(formatDateTime(job.scheduled_at)) + "</span>" +
                '<span class="' + cls + '">' + escapeHtml(statusLabel) + "</span></div>" +
                '<div class="sp-job-text">' + escapeHtml(job.text_preview || "") + "</div>" +
                (job.error ? '<div class="sp-missing">' + escapeHtml(job.error) + "</div>" : "") +
                (cancel ? '<div class="sp-job-actions">' + cancel + "</div>" : "") +
                "</div>";
        }).join("");
    }

    function cancelJob(jobId) {
        if (!jobId) return;
        api("/jobs/" + encodeURIComponent(jobId) + "/cancel", { method: "POST", body: {} }).then(function () {
            toast("定时任务已取消", "success");
            loadJobs();
        }).catch(function (error) {
            toast("取消失败：" + error.message, "error");
        });
    }

    // ── History ────────────────────────────────────────────────────────────
    function loadHistory() {
        return api("/history").then(function (data) {
            S.history = Array.isArray(data.messages) ? data.messages : [];
            renderHistory();
        }).catch(function (error) {
            $("historyList").innerHTML = '<div class="sp-empty-small">房间消息读取失败：' + escapeHtml(error.message) + "</div>";
        });
    }

    function renderHistory() {
        var list = S.history || [];
        if (!list.length) {
            $("historyList").innerHTML = '<div class="sp-empty-small">暂无消息</div>';
            return;
        }
        $("historyList").innerHTML = list.slice().reverse().map(function (message) {
            return '<div class="sp-history' + (message.is_account ? " is-account" : "") + '">' +
                '<div class="sp-history-meta"><span>' + escapeHtml(formatDateTime(message.time)) + "</span>" +
                "<span>" + escapeHtml(message.sender_name || "") + "</span>" +
                (message.is_account ? "<span>小助理</span>" : "") + "</div>" +
                '<div class="sp-history-text">' + escapeHtml(message.text || "[" + (message.type || "消息") + "]") + "</div>" +
                "</div>";
        }).join("");
    }

    // ── Composer / send / schedule ─────────────────────────────────────────
    function updateCharCount() {
        var value = $("messageInput").value || "";
        $("charCount").textContent = value.length + " / 1000";
    }

    function updateSendButtons() {
        var text = $("messageInput").value.trim();
        var confirm = $("confirmWordInput").value.trim();
        var ready = Boolean(text) && confirm === "确认发送" && !S.sending;
        $("sendBtn").disabled = !ready;
        $("scheduleBtn").disabled = !ready || !$("scheduleTime").value;
    }

    function setMode(mode) {
        S.mode = mode === "schedule" ? "schedule" : "now";
        document.querySelectorAll(".sp-mode-btn").forEach(function (button) {
            button.classList.toggle("is-active", button.dataset.mode === S.mode);
        });
        $("scheduleFields").hidden = S.mode !== "schedule";
        $("sendBtn").hidden = S.mode !== "now";
        $("scheduleBtn").hidden = S.mode !== "schedule";
        if (S.mode === "schedule" && !$("scheduleTime").value) {
            var next = new Date(Date.now() + 10 * 60 * 1000);
            $("scheduleTime").value = localInputValue(next);
        }
        updateSendButtons();
    }

    function sendNow() {
        if (S.sending) return;
        var text = $("messageInput").value.trim();
        var confirm = $("confirmWordInput").value.trim();
        showError($("sendError"), "");
        if (!text) {
            showError($("sendError"), "请先填入或输入要发送的行程消息");
            return;
        }
        if (confirm !== "确认发送") {
            showError($("sendError"), "请输入确认词“确认发送”");
            return;
        }
        S.sending = true;
        updateSendButtons();
        $("sendBtn").textContent = "发送中…";
        api("/send", { method: "POST", body: { text: text, confirm: confirm } }).then(function (data) {
            toast("已发送到陈嘉仪公开房间", "success");
            track("send", { length: text.length });
            if (data.last_sent) renderLastSent(data.last_sent);
            if (data.last_sent && data.last_sent.state === "sent") {
                $("draftBadge").textContent = "已发送当前文案";
                $("draftBadge").className = "sp-badge is-ok";
            }
            loadStatus();
            loadJobs();
            loadHistory();
        }).catch(function (error) {
            showError($("sendError"), "发送失败：" + error.message);
            toast("发送失败：" + error.message, "error");
        }).finally(function () {
            S.sending = false;
            $("sendBtn").textContent = "立即发送";
            updateSendButtons();
        });
    }

    function createJob() {
        if (S.sending) return;
        var text = $("messageInput").value.trim();
        var confirm = $("confirmWordInput").value.trim();
        var scheduledAt = toShanghaiIso($("scheduleTime").value);
        showError($("sendError"), "");
        if (!text) {
            showError($("sendError"), "请先填入或输入要发送的行程消息");
            return;
        }
        if (confirm !== "确认发送") {
            showError($("sendError"), "请输入确认词“确认发送”");
            return;
        }
        if (!scheduledAt) {
            showError($("sendError"), "请选择定时发送时间");
            return;
        }
        S.sending = true;
        updateSendButtons();
        $("scheduleBtn").textContent = "创建中…";
        api("/jobs", {
            method: "POST",
            body: { text: text, scheduled_at: scheduledAt, confirm: confirm }
        }).then(function () {
            toast("定时任务已创建", "success");
            track("schedule", { length: text.length });
            loadJobs();
        }).catch(function (error) {
            showError($("sendError"), "创建定时任务失败：" + error.message);
            toast("创建定时任务失败：" + error.message, "error");
        }).finally(function () {
            S.sending = false;
            $("scheduleBtn").textContent = "创建定时发送";
            updateSendButtons();
        });
    }

    // ── Events ─────────────────────────────────────────────────────────────
    $("loginForm").addEventListener("submit", function (event) {
        event.preventDefault();
        var password = $("loginPassword").value;
        var button = $("loginSubmit");
        button.disabled = true;
        button.textContent = "验证中…";
        showError($("loginError"), "");
        api("/login", { method: "POST", body: { password: password } }).then(function () {
            showApp();
            loadAll();
        }).catch(function (error) {
            showError($("loginError"), error.message || "密码错误");
        }).finally(function () {
            button.disabled = false;
            button.textContent = "进入";
        });
    });

    $("logoutBtn").addEventListener("click", logoutPage);
    $("refreshBtn").addEventListener("click", function () {
        loadAll();
        toast("已刷新");
    });
    $("historyRefreshBtn").addEventListener("click", loadHistory);
    $("copyDraftBtn").addEventListener("click", function () {
        copyText(S.draft && S.draft.text, "发布稿");
    });
    $("fillDraftBtn").addEventListener("click", fillComposer);
    $("sendBtn").addEventListener("click", sendNow);
    $("scheduleBtn").addEventListener("click", createJob);
    $("messageInput").addEventListener("input", function () {
        S.composerDirty = true;
        updateCharCount();
        updateSendButtons();
    });
    $("confirmWordInput").addEventListener("input", updateSendButtons);
    $("scheduleTime").addEventListener("input", updateSendButtons);
    document.querySelectorAll(".sp-mode-btn").forEach(function (button) {
        button.addEventListener("click", function () { setMode(button.dataset.mode); });
    });
    $("jobList").addEventListener("click", function (event) {
        var target = event.target.closest("[data-cancel-job]");
        if (!target) return;
        event.preventDefault();
        cancelJob(target.getAttribute("data-cancel-job"));
    });

    function startTimers() {
        clearInterval(S.jobTimer);
        clearInterval(S.historyTimer);
        S.jobTimer = setInterval(function () {
            if (!document.hidden && S.verified) loadJobs();
        }, 15000);
        S.historyTimer = setInterval(function () {
            if (!document.hidden && S.verified) loadHistory();
        }, 45000);
    }

    document.addEventListener("visibilitychange", function () {
        if (!document.hidden && S.verified) {
            loadJobs();
            loadHistory();
        }
    });

    setMode("now");
    updateCharCount();
    updateSendButtons();
    startTimers();
    boot();
})();
