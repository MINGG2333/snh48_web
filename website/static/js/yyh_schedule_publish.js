/* ═══════════════════════════════════════════════════════════════════════════
   应援会行程发布台 / YYH Schedule Publisher
   待发布文案、紧凑证据卡片、固定账号发送、定时发送、删除自己消息
   ═══════════════════════════════════════════════════════════════════════════*/
(function () {
    "use strict";

    var BOOT = window.YYH_SCHEDULE_PUBLISH_BOOT || {};
    var API_ROOT = "/api/yyh/schedule-publish";
    var $ = function (id) { return document.getElementById(id); };
    var S = {
        verified: false,
        enabled: Boolean(BOOT.enabled),
        draft: null,
        entries: [],
        counts: null,
        status: null,
        lastSent: null,
        jobs: [],
        ownMessages: [],
        feedbackBusy: false,
        mode: "now",
        pendingSendMode: "now",
        deleteTarget: null,
        sending: false,
        composerDirty: false,
        loading: false,
        jobTimer: null,
        lastDraftSha: ""
    };

    var AUDIT_SESSION = (function () {
        try {
            if (window.crypto && window.crypto.randomUUID) return window.crypto.randomUUID().replace(/-/g, "");
        } catch (error) { /* ignore */ }
        return "yyh" + Date.now().toString(36) + Math.random().toString(36).slice(2, 10);
    })();
    var AUDIT_SEQ = 0;

    function auditEvent(eventName, data) {
        if (!S.verified) return;
        // Also feed the site-wide interaction log so the operation appears in
        // the existing admin observation pages, not only in the dedicated
        // schedule-publish trace.
        track(eventName, data || {});
        try {
            fetch(API_ROOT + "/audit", {
                method: "POST",
                credentials: "same-origin",
                cache: "no-store",
                keepalive: true,
                priority: "high",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    session_id: AUDIT_SESSION,
                    event: eventName,
                    seq: AUDIT_SEQ++,
                    client_ts: new Date().toISOString(),
                    data: data || {}
                })
            }).catch(function () { /* audit must never break the page */ });
        } catch (error) { /* audit must never break the page */ }
    }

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

    function timestampMs(value) {
        var text = String(value || "").trim();
        if (!text) return 0;
        if (/^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$/.test(text)) {
            text = text.replace(" ", "T") + "+08:00";
        }
        var ms = Date.parse(text);
        return isNaN(ms) ? 0 : ms;
    }

    function updateDraftBadge() {
        var badge = $("draftBadge");
        if (!badge) return;
        var last = S.lastSent || {};
        var scheduleUpdatedMs = timestampMs(
            (S.counts && S.counts.schedule_updated_at) || ""
        );
        var sentMs = timestampMs(last.at);
        if (!sentMs) {
            badge.textContent = "尚未发送";
            badge.className = "sp-badge is-warn";
            return;
        }
        if (scheduleUpdatedMs && scheduleUpdatedMs > sentMs) {
            badge.textContent = "上次发送后有行程更新";
            badge.className = "sp-badge is-warn";
            return;
        }
        badge.textContent = "上次发送后暂无行程更新";
        badge.className = "sp-badge is-ok";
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
            priority: "high",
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
        clearComposer();
        auditEvent("page_open", {
            path: window.location.pathname,
            referrer: String(document.referrer || "").slice(0, 200)
        });
    }

    function logoutPage() {
        auditEvent("logout", {});
        api("/logout", { method: "POST", body: {} }).finally(function () {
            showLogin("");
        });
    }

    function boot() {
        if (!S.enabled) {
            $("loginForm").querySelector("button[type=submit]").disabled = true;
            showError($("loginError"), "行程发布台未启用，请联系维护者。");
            return;
        }
        api("/verify").then(function () {
            showApp();
            auditEvent("session_verified", {});
            loadAll();
        }).catch(function () {
            showLogin("");
        });
    }

    function loadAll() {
        // Start the account status before evidence covers begin loading;
        // otherwise a full image queue can delay the status request.
        loadStatus();
        loadDraft();
        loadJobs();
        loadOwnMessages();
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
            updateCharCount();
            updateSendButtons();
            if (S.lastDraftSha && S.draft.sha256 && S.lastDraftSha !== S.draft.sha256 &&
                $("messageInput").value.trim() && $("messageInput").value.trim() !== S.draft.text.trim()) {
                showBanner("文案已更新。发送框里仍是旧内容，点击“填入当前文案”可替换。");
            }
            S.lastDraftSha = S.draft.sha256 || "";
            auditEvent("draft_loaded", {
                future_rows: (S.counts && S.counts.future_rows) || 0,
                evidence_count: S.entries.length || 0,
                draft_chars: S.draft.chars || 0,
                draft_sha256: S.draft.sha256 || "",
                generated_at: S.draft.generated_at || ""
            });
        }).catch(function (error) {
            $("draftText").textContent = "文案读取失败：" + error.message;
            $("draftBadge").textContent = "读取失败";
            $("draftBadge").className = "sp-badge is-bad";
        });
    }

    function renderDraft(data) {
        var draft = data.draft || {};
        $("draftText").textContent = draft.text || "";
        var generated = draft.generated_at ? formatDateTime(draft.generated_at) : "未知";
        var softLimit = (data.counts && data.counts.recommended_chars) || 300;
        $("draftMeta").innerHTML =
            "<span>更新于 <strong>" + escapeHtml(generated) + "</strong></span>" +
            "<span><strong>" + escapeHtml(data.counts && data.counts.future_rows || 0) + "</strong> 条未来行程</span>" +
            (draft.over_limit ? '<span class="sp-meta-warn">超过建议 ' + escapeHtml(softLimit) + " 字</span>" : "");
        S.lastSent = data.last_sent || S.lastSent || {};
        updateDraftBadge();
    }

    function showBanner(message) {
        var el = $("banner");
        el.innerHTML = "<div>• " + escapeHtml(message) + "</div>";
        el.hidden = false;
    }

    function fillComposer(source) {
        if (!S.draft || !S.draft.text) {
            toast("文案还没有读取成功", "error");
            return;
        }
        $("messageInput").value = S.draft.text;
        auditEvent("fill_composer", {
            source: source || "unknown",
            length: S.draft.text.length,
            draft_sha256: S.draft.sha256 || ""
        });
        S.composerDirty = false;
        updateCharCount();
        updateSendButtons();
        $("messageInput").focus();
        toast("已填入发送框", "success");
    }

    function copyText(text, label) {
        var value = String(text || "");
        if (!value) {
            toast("没有可复制的内容", "error");
            return;
        }
        function done() {
            toast((label || "内容") + "已复制", "success");
            auditEvent("copy_text", { label: label || "text", length: value.length });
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

    // ── Evidence cards ─────────────────────────────────────────────────────
    function sourceSummary(item) {
        var bits = [];
        var official = (item.links || []).filter(function (link) {
            return link.label === "SNH48官博" || link.label === "嘉仪微博";
        }).length;
        if (official) bits.push("官方链接 " + official);
        if ((item.room_messages || []).length) bits.push("口袋消息 " + item.room_messages.length);
        if ((item.images || []).length) bits.push("图片 " + item.images.length);
        if (!bits.length && (item.remark || item.description)) bits.push("文字备注");
        return bits.join(" · ") || "暂无附加证据";
    }

    function cardImage(item) {
        var image = "";
        if ((item.images || []).length) {
            image = item.images[0];
        } else {
            var messages = item.room_messages || [];
            for (var i = 0; i < messages.length; i += 1) {
                if (messages[i].image_url) { image = messages[i].image_url; break; }
            }
        }
        // Small Weibo thumbnails keep the card backgrounds light enough that
        // they never block the high-priority account/message requests.
        return String(image || "")
            .replace("/image-proxy/orj1080/", "/image-proxy/thumbnail/")
            .replace("/image-proxy/orj960/", "/image-proxy/thumbnail/")
            .replace("/image-proxy/large/", "/image-proxy/thumbnail/");
    }

    function cardLinks(item) {
        return (item.links || []).filter(function (link) {
            return Boolean(safeUrl(link.url));
        });
    }

    function shortMessageTime(value) {
        var text = String(value || "");
        var match = text.match(/^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}:\d{2})/);
        return match ? match[2] + "-" + match[3] + " " + match[4] : text;
    }

    function renderEvidence() {
        var container = $("evidenceList");
        $("evidenceCount").textContent = (S.entries.length || 0) + " 条";
        if (!S.entries.length) {
            container.innerHTML = '<div class="sp-empty">当前没有未来行程。</div>';
            renderFeedbackTargets();
            return;
        }
        container.innerHTML = S.entries.map(function (item, index) {
            var title = item.display_name || item.name || "未命名行程";
            var timeBits = [];
            if (item.time) timeBits.push(item.time);
            if (item.weekday) timeBits.push("周" + item.weekday);
            var messages = item.room_messages || [];
            var badges = (item.badges || []).filter(function (badge) {
                return badge === "图片" || badge === "仅备注";
            }).map(function (badge) {
                var label = badge;
                if (badge === "图片") label += " " + (item.images || []).length;
                var cls = "sp-badge";
                if (badge === "图片") cls += " is-ok";
                if (badge === "仅备注") cls += " is-warn";
                return '<span class="' + cls + '">' + escapeHtml(label) + "</span>";
            }).join("");
            var messageRows = messages.map(function (message) {
                var meta = [];
                if (message.time) meta.push(shortMessageTime(message.time));
                if (message.sender_name) meta.push(message.sender_name);
                var text = message.text || (message.image_url ? "[图片]" : "[" + (message.type || "消息") + "]");
                var tip = meta.concat([text]).join(" · ");
                if (messages.length === 1 && text.length > 120) {
                    return "";
                }
                return '<div class="sp-ev-msg" title="' + escapeHtml(tip) + '">' +
                    '<span class="sp-ev-msg-text">' + escapeHtml(text) + "</span></div>";
            }).join("");
            var image = cardImage(item);
            var links = cardLinks(item);
            var firstByLabel = [];
            var repeated = [];
            var labelSeen = {};
            links.forEach(function (link) {
                var label = link.label || "链接";
                if (labelSeen[label]) {
                    repeated.push(link);
                } else {
                    labelSeen[label] = 1;
                    firstByLabel.push(link);
                }
            });
            var displayLinks = firstByLabel.concat(repeated);
            var displayCounts = {};
            var linksHtml = displayLinks.map(function (link) {
                var label = link.label || "链接";
                var seen = (displayCounts[label] || 0) + 1;
                displayCounts[label] = seen;
                if (seen > 1) label += " " + seen;
                return '<a class="sp-card-link" href="' + escapeHtml(safeUrl(link.url)) + '" target="_blank" rel="noopener noreferrer" title="' + escapeHtml(link.url) + '">' +
                    '<i class="fas fa-arrow-up-right-from-square"></i>' + escapeHtml(label) + "</a>";
            }).join("");
            return '<article class="sp-evidence sp-evidence-tile" data-evidence-index="' + index + '" tabindex="0" role="button" aria-label="查看行程详情">' +
                (image ? '<div class="sp-ev-cover" data-card-image="' + escapeHtml(image) + '"></div>' : "") +
                '<div class="sp-ev-head"><span class="sp-date-pill">' + escapeHtml(item.date || "") + "</span>" +
                (item.type ? '<span class="sp-ev-type">' + escapeHtml(item.type) + "</span>" : "") + "</div>" +
                '<h3 class="sp-ev-title">' + escapeHtml(title) + "</h3>" +
                '<div class="sp-ev-meta">' + escapeHtml(timeBits.join(" · ")) + "</div>" +
                (item.location ? '<div class="sp-ev-meta"><i class="fas fa-location-dot"></i> ' + escapeHtml(item.location) + "</div>" : "") +
                (badges ? '<div class="sp-badge-row">' + badges + "</div>" : "") +
                (linksHtml ? '<div class="sp-ev-links">' + linksHtml + "</div>" : "") +
                (messageRows ? '<div class="sp-ev-msgs">' + messageRows + "</div>" : "") +
                '<div class="sp-ev-foot"><span>详情</span><i class="fas fa-chevron-right"></i></div>' +
                "</article>";
        }).join("");
        renderFeedbackTargets();
        setTimeout(loadCardImages, 240);
    }

    function renderFeedbackTargets() {
        var select = $("feedbackTarget");
        if (!select) return;
        var previous = select.value;
        var options = ['<option value="">不指定（按反馈文本匹配）</option>'];
        (S.entries || []).forEach(function (item, index) {
            var name = item.display_name || item.name || "未命名行程";
            options.push(
                '<option value="' + index + '">' +
                escapeHtml((item.date || "") + " " + name) +
                "</option>"
            );
        });
        select.innerHTML = options.join("");
        if (previous && Number(previous) < (S.entries || []).length) {
            select.value = previous;
        }
    }

    function updateFeedbackCount() {
        var input = $("feedbackInput");
        var count = $("feedbackCount");
        if (!input || !count) return;
        var max = (S.counts && S.counts.feedback_max_chars) ||
            (S.status && S.status.limits && S.status.limits.feedback_max_chars) || 600;
        input.maxLength = max;
        var length = input.value.length;
        count.textContent = length + " / " + max;
        count.classList.toggle("is-warn", length > Math.floor(max * 0.85));
    }

    function submitFeedback() {
        if (S.feedbackBusy) return;
        var input = $("feedbackInput");
        var select = $("feedbackTarget");
        var text = input ? input.value.trim() : "";
        var targetIndex = select && select.value !== "" ? Number(select.value) : -1;
        var target = targetIndex >= 0 ? (S.entries[targetIndex] || {}) : {};
        showError($("feedbackError"), "");
        $("feedbackResult").hidden = true;
        if (!text) {
            showError($("feedbackError"), "请先填写行程反馈");
            input.focus();
            return;
        }
        var maxFeedback = Number(input.maxLength) || 600;
        if (text.length > maxFeedback) {
            showError($("feedbackError"), "反馈最多 " + maxFeedback + " 字");
            input.focus();
            return;
        }
        S.feedbackBusy = true;
        var button = $("feedbackSubmitBtn");
        button.disabled = true;
        button.textContent = "提交中…";
        auditEvent("feedback_submit", {
            length: text.length,
            target_date: target.date || "",
            target_name: target.display_name || target.name || ""
        });
        api("/feedback", {
            method: "POST",
            body: {
                text: text,
                date: target.date || "",
                event: target.display_name || target.name || ""
            }
        }).then(function (data) {
            input.value = "";
            select.value = "";
            updateFeedbackCount();
            $("feedbackResult").textContent =
                "已提交给网站维护组（编号 " + (data.id || "").slice(0, 8) + "）。" +
                "能唯一匹配的行程更正会自动更新文案；取消、删除、新增或冲突项会转网站维护组确认。";
            $("feedbackResult").hidden = false;
            auditEvent("feedback_success", { id: data.id || "", target_date: target.date || "" });
            toast("行程反馈已提交", "success");
        }).catch(function (error) {
            var message = String((error && error.message) || "提交失败");
            showError($("feedbackError"), message);
            auditEvent("feedback_failure", { error: message.slice(0, 160) });
        }).finally(function () {
            S.feedbackBusy = false;
            button.disabled = false;
            button.textContent = "提交反馈";
        });
    }

    function loadCardImages() {
        var cards = Array.prototype.slice.call(
            document.querySelectorAll("#evidenceList [data-card-image]")
        ).filter(function (card) {
            return card.getAttribute("data-card-image");
        });
        function next() {
            if (!cards.length) return;
            var card = cards.shift();
            var url = card.getAttribute("data-card-image") || "";
            if (!url) { next(); return; }
            var safe = url.replace(/\\/g, "%5C").replace(/"/g, "%22");
            card.style.backgroundImage =
                'linear-gradient(180deg,rgba(8,8,18,.18) 0%,rgba(8,8,18,.62) 45%,rgba(8,8,18,.94) 100%),url("' + safe + '")';
            card.classList.add("has-bg");
            setTimeout(next, 120);
        }
        // One background at a time keeps the image loader from blocking the
        // status and own-message requests.
        next();
    }

    function detailHtml(item) {
        var title = item.display_name || item.name || "未命名行程";
        var subParts = [];
        if (item.time) subParts.push(item.time);
        if (item.weekday) subParts.push("周" + item.weekday);
        if (item.type) subParts.push(item.type);
        if (item.location) subParts.push(item.location);

        var linkItems = [];
        var seenUrls = {};
        (item.links || []).forEach(function (link) {
            var url = safeUrl(link.url);
            if (!url || seenUrls[url]) return;
            seenUrls[url] = true;
            linkItems.push({label: link.label || "链接", url: url});
        });
        var officialLinks = linkItems.filter(function (link) {
            return link.label === "SNH48官博" || link.label === "嘉仪微博";
        });
        var ticketLinks = linkItems.filter(function (link) {
            return link.label === "竞价页" || link.label === "票务页";
        });
        var biliLinks = linkItems.filter(function (link) {
            return link.label === "B站" || link.label === "视频";
        });
        var otherLinks = linkItems.filter(function (link) {
            return officialLinks.indexOf(link) < 0 && ticketLinks.indexOf(link) < 0 && biliLinks.indexOf(link) < 0;
        });
        var messageItems = (item.room_messages || []).map(function (message) {
            return {
                time: message.time || "",
                sender: message.sender_name || "",
                room: message.room_label || "",
                text: message.text || "[" + (message.type || "消息") + "]",
                image: message.image_url || ""
            };
        });

        var citationState = {official: 0, ticket: 0, bili: 0, other: 0, message: 0};
        function nextCitation(category, advance) {
            var buckets = {
                official: officialLinks,
                ticket: ticketLinks,
                bili: biliLinks,
                other: otherLinks,
                message: messageItems
            };
            var bucket = buckets[category] || [];
            if (!bucket.length) {
                if (category !== "official" && officialLinks.length) return nextCitation("official", advance);
                if (category !== "message" && messageItems.length) return nextCitation("message", advance);
                return null;
            }
            var index;
            if (!advance && category === "official" && citationState.official > 0) {
                index = (citationState.official - 1) % bucket.length;
            } else {
                index = citationState[category] % bucket.length;
                citationState[category] += 1;
            }
            if (category === "message") {
                return {id: "m" + (index + 1), label: "M" + (index + 1)};
            }
            var link = bucket[index];
            var linkIndex = linkItems.indexOf(link) + 1;
            return {id: String(linkIndex), label: String(linkIndex)};
        }
        function citeMarker(category, advance) {
            var ref = nextCitation(category, advance);
            if (!ref) return "";
            return ' <a class="sp-cite" href="#cite-' + ref.id + '">[' + ref.label + ']</a>';
        }
        function noteCategory(text) {
            if (/^票务[:：]/.test(text) && ticketLinks.length) return "ticket";
            if (/房间|本人消息|自报/.test(text) && messageItems.length) return "message";
            if (/^来源[:：]|SNH48官博|官博|微博/.test(text) && officialLinks.length) return "official";
            if (/B站|视频|回放|BV/i.test(text) && biliLinks.length) return "bili";
            if (/票务|竞价|开售|售票|票价/.test(text) && ticketLinks.length) return "ticket";
            if (/场地|地址|场馆/.test(text) && officialLinks.length) return "official";
            if (officialLinks.length) return "official";
            if (messageItems.length) return "message";
            return "";
        }
        function citationNote(text) {
            var segments = String(text || "").split(/[；;]/).map(function (part) {
                return part.trim();
            }).filter(Boolean);
            if (!segments.length) return "";
            var lines = segments.map(function (segment) {
                var category = noteCategory(segment);
                var advance = category === "official"
                    ? /^来源[:：]|SNH48官博|官博|微博/.test(segment)
                    : true;
                return '<p class="sp-cite-line">' + escapeHtml(segment) + citeMarker(category, advance) + "</p>";
            }).join("");
            return '<div class="sp-evidence-block"><h4>来源说明</h4>' + lines + "</div>";
        }

        var messageQuotes = messageItems.map(function (message, index) {
            var meta = [];
            if (message.time) meta.push(message.time);
            if (message.sender) meta.push(message.sender);
            if (message.room) meta.push(message.room);
            var ref = "M" + (index + 1);
            var html = '<div class="sp-quote" id="cite-m' + (index + 1) + '">' +
                '<div class="sp-quote-meta">' + meta.map(escapeHtml).join(" · ") +
                ' <a class="sp-cite" href="#cite-m' + (index + 1) + '">[' + ref + "]</a></div>" +
                "<div>" + escapeHtml(message.text) + "</div>";
            if (message.image) {
                html += '<a href="' + escapeHtml(message.image) + '" target="_blank" rel="noopener noreferrer">' +
                    '<img class="sp-quote-image" loading="lazy" decoding="async" fetchpriority="low" src="' + escapeHtml(message.image) + '" alt="口袋消息图片"></a>';
            }
            return html + "</div>";
        }).join("");

        var images = (item.images || []).map(function (url) {
            var safe = safeUrl(url) || String(url || "");
            if (!safe) return "";
            return '<a href="' + escapeHtml(safe) + '" target="_blank" rel="noopener noreferrer">' +
                '<img loading="lazy" decoding="async" fetchpriority="low" src="' + escapeHtml(safe) + '" alt="行程图片"></a>';
        }).join("");

        var referenceRows = [];
        linkItems.forEach(function (link, index) {
            referenceRows.push(
                '<div class="sp-cite-ref" id="cite-' + (index + 1) + '">' +
                '<span class="sp-cite-ref-label">[' + (index + 1) + "]</span> " +
                '<span class="sp-cite-ref-kind">' + escapeHtml(link.label) + "</span> " +
                '<a href="' + escapeHtml(link.url) + '" target="_blank" rel="noopener noreferrer">' +
                escapeHtml(link.url) + "</a></div>"
            );
        });
        messageItems.forEach(function (message, index) {
            var meta = [];
            if (message.time) meta.push(message.time);
            if (message.sender) meta.push(message.sender);
            if (message.room) meta.push(message.room);
            referenceRows.push(
                '<div class="sp-cite-ref" id="cite-m' + (index + 1) + '">' +
                '<span class="sp-cite-ref-label">[M' + (index + 1) + "]</span> " +
                '<span class="sp-cite-ref-kind">口袋消息</span> ' +
                escapeHtml(meta.join(" · ")) + "</div>"
            );
        });
        var references = referenceRows.length
            ? '<div class="sp-evidence-block"><h4>引用来源</h4><div class="sp-cite-list">' +
                referenceRows.join("") + "</div></div>"
            : "";

        return '<div class="sp-detail-head"><div class="sp-date-pill">' + escapeHtml(item.date || "") + "</div>" +
            "<h3>" + escapeHtml(title) + "</h3><p>" + escapeHtml(subParts.join(" · ")) + "</p></div>" +
            (messageQuotes ? '<div class="sp-evidence-block"><h4>口袋消息</h4>' + messageQuotes + "</div>" : "") +
            (images ? '<div class="sp-evidence-block"><h4>图片</h4><div class="sp-image-grid">' + images + "</div></div>" : "") +
            (item.remark ? citationNote(item.remark) : "") +
            (item.description ? '<div class="sp-evidence-block"><h4>补充说明</h4><div class="sp-detail-text">' + escapeHtml(item.description) + "</div></div>" : "") +
            references;
    }

    function openEvidence(index) {
        var item = S.entries[Number(index)];
        if (!item) return;
        auditEvent("evidence_open", {
            index: Number(index) || 0,
            date: item.date || "",
            type: item.type || "",
            name: item.display_name || item.name || ""
        });
        $("evidenceModalTitle").textContent = item.display_name || item.name || "行程证据";
        $("evidenceModalBody").innerHTML = detailHtml(item);
        openModal("evidenceModal");
    }

    // ── Target / account / last sent ───────────────────────────────────────
    function renderTarget(target) {
        if (!target) return;
        $("targetRoom").textContent = target.room_name || "陈嘉仪公开房间";
        $("targetAccount").textContent = target.account_name || BOOT.accountName || "嘉仪行程小助理";
    }

    function isAccountSendable() {
        var account = S.status && S.status.account;
        return Boolean(account && account.personal && account.has_token && !account.in_pool && account.token_valid === true);
    }

    function accountBlockNotice() {
        var account = S.status && S.status.account;
        if (account && account.token_valid === false) {
            return {
                title: "小助理账号登录已过期",
                text: "请网站维护组在“社交凭据管理”页的“行程发布台小助理账号登录”入口重新登录小助理账号后再发送。"
            };
        }
        if (!S.status || !account || account.token_valid === null || account.token_valid === undefined) {
            return {
                title: "账号状态暂时无法确认",
                text: "请稍后刷新再试；如持续无法确认，请联系网站维护组检查小助理账号登录状态。"
            };
        }
        return {
            title: "暂时无法发送",
            text: "当前小助理账号不可用，请联系网站维护组检查账号状态。"
        };
    }

    function loadStatus() {
        return api("/status").then(function (data) {
            S.status = data;
            renderTarget(data.target || {});
            renderAccount();
            renderLastSent(data.last_sent || {});
            auditEvent("status_loaded", { sendable: isAccountSendable() });
        }).catch(function () {
            S.status = {};
            renderAccount();
        });
    }

    function renderAccount() {
        var badge = $("sendBadge");
        if (!badge) return;
        if (!S.status) {
            badge.textContent = "状态读取中";
            badge.className = "sp-badge is-warn";
            return;
        }
        var account = S.status.account;
        if (!account) {
            badge.textContent = "不可发送";
            badge.className = "sp-badge is-bad";
            return;
        }
        var sendable = isAccountSendable();
        if (sendable) {
            badge.textContent = "可发送";
            badge.className = "sp-badge is-ok";
        } else if (account.token_valid === false) {
            badge.textContent = "登录已过期";
            badge.className = "sp-badge is-bad";
        } else if (account.token_valid === null || account.token_valid === undefined) {
            badge.textContent = "状态待确认";
            badge.className = "sp-badge is-warn";
        } else {
            badge.textContent = "不可发送";
            badge.className = "sp-badge is-bad";
        }
    }

    function renderLastSent(lastSent) {
        if (!lastSent || !lastSent.state) return;
        S.lastSent = lastSent;
        updateDraftBadge();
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
                paused_auth: "等待账号恢复",
                unknown: "结果未知"
            }[job.status] || job.status;
            var cls = "sp-job-status";
            if (job.status === "sent") cls += " is-sent";
            if (job.status === "failed" || job.status === "unknown") cls += " is-failed";
            if (job.status === "scheduled" || job.status === "sending" || job.status === "paused_auth") cls += " is-scheduled";
            var cancel = (job.status === "scheduled" || job.status === "paused_auth")
                ? '<button class="rm-btn rm-btn-small rm-btn-ghost" data-cancel-job="' + escapeHtml(job.id) + '" type="button">取消</button>'
                : "";
            return '<div class="sp-job">' +
                '<div class="sp-job-head"><span>' + escapeHtml(formatDateTime(job.scheduled_at)) + "</span>" +
                '<span class="' + cls + '">' + escapeHtml(statusLabel) + "</span></div>" +
                '<div class="sp-job-text">' + escapeHtml(job.text_preview || "") + "</div>" +
                (job.error ? '<div class="sp-missing"><strong>口袋反馈：</strong>' + escapeHtml(job.error) + "</div>" : "") +
                (cancel ? '<div class="sp-job-actions">' + cancel + "</div>" : "") +
                "</div>";
        }).join("");
    }

    function cancelJob(jobId) {
        if (!jobId) return;
        auditEvent("job_cancel", { job_id: jobId });
        api("/jobs/" + encodeURIComponent(jobId) + "/cancel", { method: "POST", body: {} }).then(function () {
            toast("定时任务已取消", "success");
            loadJobs();
        }).catch(function (error) {
            toast("取消失败：" + error.message, "error");
        });
    }

    // ── Own sent messages (delete only) ────────────────────────────────────
    function loadOwnMessages(silent) {
        return api("/own-messages").then(function (data) {
            S.ownMessages = Array.isArray(data.messages) ? data.messages : [];
            renderOwnMessages();
            auditEvent("own_messages_loaded", { count: S.ownMessages.length });
        }).catch(function (error) {
            if (!silent) {
                $("ownMessagesList").innerHTML = '<div class="sp-empty-small">发送记录读取失败：' + escapeHtml(error.message) + "</div>";
            }
        });
    }

    function updateOwnScrollIndicator() {
        var list = $("ownMessagesList");
        var bar = $("ownMessagesScrollbar");
        var thumb = $("ownMessagesThumb");
        if (!list || !bar || !thumb) return;
        var overflow = list.scrollHeight - list.clientHeight;
        if (overflow <= 2) {
            bar.hidden = true;
            return;
        }
        bar.hidden = false;
        var trackHeight = bar.clientHeight;
        if (!trackHeight) {
            requestAnimationFrame(updateOwnScrollIndicator);
            return;
        }
        var ratio = list.clientHeight / list.scrollHeight;
        var thumbHeight = Math.max(24, Math.round(trackHeight * ratio));
        var maxTop = Math.max(0, trackHeight - thumbHeight);
        var top = maxTop * (list.scrollTop / overflow);
        thumb.style.height = thumbHeight + "px";
        thumb.style.top = Math.round(top) + "px";
    }

    function renderOwnMessages() {
        var list = (S.ownMessages || []).slice().sort(function (left, right) {
            return Number(right.msg_time || 0) - Number(left.msg_time || 0);
        });
        S.ownMessages = list;
        $("ownMessagesCount").textContent = list.length + " 条";
        if (!list.length) {
            $("ownMessagesList").innerHTML = '<div class="sp-empty-small">还没有发送记录</div>';
            $("ownMessagesScrollbar").hidden = true;
            return;
        }
        $("ownMessagesList").innerHTML = list.map(function (message, index) {
            return '<div class="sp-own">' +
                '<div class="sp-own-head"><span>' + escapeHtml(formatDateTime(message.time)) + "</span>" +
                '<button class="rm-btn rm-btn-small rm-btn-ghost" data-delete-own="' + index + '" type="button">删除</button></div>' +
                '<div class="sp-own-text">' + escapeHtml(message.text || "[" + (message.type || "消息") + "]") + "</div>" +
                "</div>";
        }).join("");
        setTimeout(updateOwnScrollIndicator, 30);
    }

    function openDeleteConfirm(index) {
        var message = (S.ownMessages || [])[Number(index)];
        if (!message) return;
        S.deleteTarget = message;
        auditEvent("delete_confirm_open", { msg_id: message.id || "" });
        $("deleteConfirmPreview").textContent = message.text || "";
        showError($("deleteConfirmError"), "");
        openModal("deleteConfirmModal");
    }

    function confirmDelete() {
        if (!S.deleteTarget) return;
        var message_id = S.deleteTarget.id || "";
        var button = $("deleteConfirmBtn");
        button.disabled = true;
        button.textContent = "删除中…";
        showError($("deleteConfirmError"), "");
        auditEvent("delete_submit", { msg_id: S.deleteTarget.id || "" });
        api("/delete", {
            method: "POST",
            body: {
                msg_id_client: S.deleteTarget.id,
                msg_time: S.deleteTarget.msg_time,
                confirm: "确认删除"
            }
        }).then(function () {
            closeModal("deleteConfirmModal");
            S.deleteTarget = null;
            toast("消息已删除", "success");
            auditEvent("delete_success", { msg_id: message_id });
            loadStatus().finally(loadOwnMessages);
        }).catch(function (error) {
            auditEvent("delete_failure", { error: String(error.message || "").slice(0, 160) });
            showError($("deleteConfirmError"), "删除失败：" + error.message);
        }).finally(function () {
            button.disabled = false;
            button.textContent = "确认删除";
        });
    }

    // ── Composer / send / schedule ─────────────────────────────────────────
    function clearComposer() {
        $("messageInput").value = "";
        S.composerDirty = false;
        updateCharCount();
        updateSendButtons();
    }

    function updateCharCount() {
        var value = $("messageInput").value || "";
        var limits = (S.status && S.status.limits) || (S.draft && S.draft.limits) || {};
        var max = limits.max_text_length || (S.counts && S.counts.max_text_length) || 1000;
        var soft = limits.recommended_text_length || (S.counts && S.counts.recommended_chars) || 300;
        var count = $("charCount");
        count.textContent = value.length + " / " + max + " · 建议 " + soft + " 字内";
        count.classList.toggle("is-warn", value.length > soft);
        count.title = "口袋48文本消息平台上限 " + max + " 字；超过 " + soft + " 字会提示精简，但不阻止发送。";
    }

    function updateSendButtons() {
        var text = $("messageInput").value.trim();
        var ready = Boolean(text) && !S.sending;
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
        auditEvent("mode_change", { mode: S.mode });
        if (S.mode === "schedule" && !$("scheduleTime").value) {
            $("scheduleTime").value = localInputValue(new Date(Date.now() + 10 * 60 * 1000));
        }
        updateSendButtons();
    }

    function openSendConfirm(mode) {
        if (!isAccountSendable()) {
            var blocked = accountBlockNotice();
            showSupportNotice(blocked.title, blocked.text);
            return;
        }
        var text = $("messageInput").value.trim();
        showError($("sendError"), "");
        if (!text) {
            showError($("sendError"), "请先填入或输入要发送的行程消息");
            return;
        }
        if (mode === "schedule" && !toShanghaiIso($("scheduleTime").value)) {
            showError($("sendError"), "请选择定时发送时间");
            return;
        }
        S.pendingSendMode = mode;
        auditEvent("send_confirm_open", { mode: mode, text_length: text.length });
        $("sendConfirmTitle").textContent = mode === "schedule" ? "确认定时发送" : "确认发送";
        $("sendConfirmBtn").textContent = mode === "schedule" ? "确认创建定时发送" : "确认发送";
        $("sendConfirmTarget").innerHTML = "<strong>陈嘉仪公开房间</strong> · 嘉仪行程小助理";
        $("sendConfirmPreview").textContent = text;
        $("sendConfirmNote").textContent = mode === "schedule"
            ? "将在 " + formatDateTime(toShanghaiIso($("scheduleTime").value)) + " 自动发送。"
            : "发送后会显示在陈嘉仪公开房间。";
        showError($("sendConfirmError"), "");
        openModal("sendConfirmModal");
    }

    function confirmPendingSend() {
        if (S.pendingSendMode === "schedule") {
            createJob();
        } else {
            sendNow();
        }
    }

    function sendNow() {
        if (S.sending) return;
        if (!isAccountSendable()) {
            var blocked = accountBlockNotice();
            showSupportNotice(blocked.title, blocked.text);
            return;
        }
        var text = $("messageInput").value.trim();
        S.sending = true;
        updateSendButtons();
        auditEvent("send_submit", { text_length: text.length });
        var button = $("sendConfirmBtn");
        button.disabled = true;
        button.textContent = "发送中…";
        showError($("sendConfirmError"), "");
        api("/send", { method: "POST", body: { text: text, confirm: "确认发送" } }).then(function (data) {
            closeModal("sendConfirmModal");
            toast("已发送到陈嘉仪公开房间", "success");
            clearComposer();
            auditEvent("send_success", { msg_id: data.msg_id_client || "", length: text.length });
            if (data.last_sent) renderLastSent(data.last_sent);
            loadStatus().finally(loadOwnMessages);
            loadJobs();
        }).catch(function (error) {
            handleSendError(error, "now");
        }).finally(function () {
            S.sending = false;
            button.disabled = false;
            button.textContent = "确认发送";
            updateSendButtons();
        });
    }

    function createJob() {
        if (S.sending) return;
        if (!isAccountSendable()) {
            var blocked = accountBlockNotice();
            showSupportNotice(blocked.title, blocked.text);
            return;
        }
        var text = $("messageInput").value.trim();
        var scheduledAt = toShanghaiIso($("scheduleTime").value);
        S.sending = true;
        updateSendButtons();
        auditEvent("schedule_submit", { text_length: text.length, scheduled_at: scheduledAt });
        var button = $("sendConfirmBtn");
        button.disabled = true;
        button.textContent = "创建中…";
        showError($("sendConfirmError"), "");
        api("/jobs", {
            method: "POST",
            body: { text: text, scheduled_at: scheduledAt, confirm: "确认发送" }
        }).then(function (data) {
            closeModal("sendConfirmModal");
            toast("定时任务已创建", "success");
            clearComposer();
            auditEvent("schedule_success", { job_id: (data.job && data.job.id) || "", scheduled_at: scheduledAt, length: text.length });
            loadJobs();
        }).catch(function (error) {
            handleSendError(error, "schedule");
        }).finally(function () {
            S.sending = false;
            button.disabled = false;
            button.textContent = "确认创建定时发送";
            updateSendButtons();
        });
    }

    function showSupportNotice(title, message) {
        $("supportModalTitle").textContent = title || "暂时无法发送";
        $("supportModalText").textContent = message || "请向网站维护组反馈";
        openModal("supportModal");
    }

    function handleSendError(error, mode) {
        var message = String((error && error.message) || "发送失败");
        if (message.indexOf("审核未通过") === 0) {
            auditEvent("review_rejected", { mode: mode, error: message.slice(0, 160) });
            closeModal("sendConfirmModal");
            showSupportNotice(
                "内容安全审核未通过",
                "请删除或修改可能包含恶意/不当内容的文本后再发送；如认为误判，请向网站维护组反馈。"
            );
            $("messageInput").focus();
            return;
        }
        if (message.indexOf("审核服务") === 0) {
            auditEvent("review_unavailable", { mode: mode, error: message.slice(0, 160) });
            closeModal("sendConfirmModal");
            showSupportNotice(
                "审核服务暂时不可用",
                "请稍后再试。\n\n如持续失败，请联系网站维护组。"
            );
            return;
        }
        if (message.indexOf("登录已过期") >= 0 || message.indexOf("登录已失效") >= 0) {
            auditEvent("send_auth_expired", { mode: mode, error: message.slice(0, 160) });
            closeModal("sendConfirmModal");
            showSupportNotice(
                "小助理账号登录已过期",
                "请网站维护组在“社交凭据管理”页的“行程发布台小助理账号登录”入口重新登录后再发送。"
            );
            loadStatus();
            return;
        }
        var outcomeUnknown = message.indexOf("无法确认") >= 0;
        auditEvent(outcomeUnknown ? "send_outcome_unknown" : "send_failure", {
            mode: mode,
            error: message.slice(0, 160)
        });
        closeModal("sendConfirmModal");
        if (outcomeUnknown) {
            showSupportNotice(
                "发送结果暂无法确认",
                "网络或口袋48连接暂时中断，暂时无法确认这条消息是否已经发出。\n\n" +
                "请先到“我发送的消息”核对；确认没有发出前，请不要重复发送。"
            );
            return;
        }
        showSupportNotice(
            "发送没有成功",
            "发送没有成功，请稍后再试。\n\n如持续失败，请联系网站维护组。"
        );
    }

    // ── Modals ─────────────────────────────────────────────────────────────
    function openModal(id) {
        var el = $(id);
        if (el) {
            el.hidden = false;
            auditEvent("modal_open", { modal: id });
        }
    }

    function closeModal(id) {
        var el = $(id);
        if (el) {
            el.hidden = true;
            auditEvent("modal_close", { modal: id });
        }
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
            auditEvent("login_success", {});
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
        auditEvent("refresh_click", {});
        loadAll();
        toast("已刷新");
    });
    $("ownMessagesRefreshBtn").addEventListener("click", function () {
        auditEvent("own_messages_refresh_click", {});
        loadOwnMessages();
    });
    $("copyDraftBtn").addEventListener("click", function () {
        copyText(S.draft && S.draft.text, "文案");
    });
    $("fillDraftBtn").addEventListener("click", function () { fillComposer("draft_card"); });
    $("fillDraftInlineBtn").addEventListener("click", function () { fillComposer("send_panel"); });
    $("sendBtn").addEventListener("click", function () {
        if (!isAccountSendable()) {
            var blocked = accountBlockNotice();
            showSupportNotice(blocked.title, blocked.text);
            return;
        }
        openSendConfirm("now");
    });
    $("scheduleBtn").addEventListener("click", function () {
        if (!isAccountSendable()) {
            var blocked = accountBlockNotice();
            showSupportNotice(blocked.title, blocked.text);
            return;
        }
        openSendConfirm("schedule");
    });
    $("sendConfirmBtn").addEventListener("click", confirmPendingSend);
    $("deleteConfirmBtn").addEventListener("click", confirmDelete);
    $("messageInput").addEventListener("input", function () {
        S.composerDirty = true;
        updateCharCount();
        updateSendButtons();
    });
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
    $("ownMessagesList").addEventListener("click", function (event) {
        var target = event.target.closest("[data-delete-own]");
        if (!target) return;
        event.preventDefault();
        openDeleteConfirm(target.getAttribute("data-delete-own"));
    });
    $("evidenceList").addEventListener("click", function (event) {
        var link = event.target.closest("a");
        if (link) {
            auditEvent("evidence_link_click", {
                label: String(link.textContent || "").trim().slice(0, 60),
                href: String(link.getAttribute("href") || "").slice(0, 300)
            });
            return;
        }
        var target = event.target.closest("[data-evidence-index]");
        if (!target) return;
        openEvidence(target.getAttribute("data-evidence-index"));
    });
    $("evidenceList").addEventListener("keydown", function (event) {
        if (event.key !== "Enter" && event.key !== " ") return;
        var target = event.target.closest("[data-evidence-index]");
        if (!target) return;
        event.preventDefault();
        openEvidence(target.getAttribute("data-evidence-index"));
    });
    $("feedbackInput").addEventListener("input", updateFeedbackCount);
    $("feedbackSubmitBtn").addEventListener("click", submitFeedback);
    document.querySelectorAll("[data-close]").forEach(function (button) {
        button.addEventListener("click", function () {
            closeModal(button.getAttribute("data-close"));
        });
    });
    document.addEventListener("keydown", function (event) {
        if (event.key !== "Escape") return;
        ["evidenceModal", "sendConfirmModal", "deleteConfirmModal", "supportModal"].forEach(closeModal);
    });

    function startTimers() {
        clearInterval(S.jobTimer);
        S.jobTimer = setInterval(function () {
            if (!document.hidden && S.verified) loadJobs();
        }, 15000);
    }

    document.addEventListener("visibilitychange", function () {
        if (!document.hidden && S.verified) {
            loadJobs();
            loadOwnMessages(true);
        }
    });
    window.addEventListener("resize", updateOwnScrollIndicator);
    $("ownMessagesList").addEventListener("scroll", updateOwnScrollIndicator, { passive: true });

    setMode("now");
    updateCharCount();
    updateFeedbackCount();
    updateSendButtons();
    startTimers();
    boot();
})();
