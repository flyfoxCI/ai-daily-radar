/* AI 热帖雷达 · 24h static frontend reader
   Data source priority:
   1) http/https: fetch("data/index.json") / fetch("data/YYYY-MM-DD.json") with no-store to avoid stale cached data-embed.js, falling back to window.__RADAR_EMBED__
   2) file:// local preview: window.__RADAR_EMBED__ from data-embed.js */
(function () {
  "use strict";

  var $ = function (id) { return document.getElementById(id); };
  var esc = function (s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  };
  var fmt = function (n) {
    return n == null ? "不可得" : Number(n).toLocaleString("en-US");
  };

  var EMB = window.__RADAR_EMBED__ || null;
  var state = {
    index: null,
    data: null,
    currentDate: "",
    source: "all",
    tier: "all"
  };

  function getEmbedded(path) {
    if (!EMB) return null;
    if (path === "index.json" && EMB.index) {
      return EMB.index;
    }
    var dateKey = path.replace(/\.json$/, "");
    if (EMB.days && EMB.days[dateKey]) {
      return EMB.days[dateKey];
    }
    return null;
  }

  function getJSON(path) {
    var embedded = getEmbedded(path);
    if (location.protocol === "file:" && embedded) {
      return Promise.resolve(embedded);
    }
    return fetch("data/" + path, { cache: "no-store" }).then(function (r) {
      if (!r.ok) throw new Error("HTTP " + r.status + " (" + path + ")");
      return r.json();
    }).catch(function (err) {
      if (embedded) return embedded;
      throw err;
    });
  }

  function renderHeader(d) {
    var m = d.meta || {};
    var items = d.items || [];
    var counts = m.counts || { total: items.length, breakout: 0 };
    var verifiedCount = items.filter(function (it) { return !!it.verified_link; }).length;

    $("brandName").textContent = m.title || "AI 热帖雷达";
    $("headerTitle").textContent = (m.title || "AI 热帖雷达") + " · 24h";
    $("heroDatePill").textContent = m.date || "—";
    $("heroSubtitle").textContent = (m.subtitle || "X 精选池 24h + XHunt 破圈") + " · 按互动降序";
    $("observationText").textContent = "今日观察 · " + (m.observation || "暂无摘要");

    $("statCutoff").textContent = m.cutoff || "—";
    $("statCounts").innerHTML =
      '<span class="stat-accent">' + esc(counts.total) + "</span> 条 / " + esc(counts.breakout || 0) + " 条";

    var likesPart = fmt(m.max_likes) + (m.max_likes_rank
      ? ' <button type="button" class="map-anchor-link" data-jump="' + m.max_likes_rank + '">#' + m.max_likes_rank + "</button>"
      : "");
    var viewsPart = (typeof m.max_views === "number" ? fmt(m.max_views) : esc(m.max_views || "不可得")) + (m.max_views_rank
      ? ' <button type="button" class="map-anchor-link" data-jump="' + m.max_views_rank + '">#' + m.max_views_rank + "</button>"
      : "");
    $("statPeaks").innerHTML = likesPart + " / " + viewsPart;
    $("statVerified").textContent = verifiedCount + " 条已一跳核验";

    var c = m.coverage || {};
    var covItems = [
      ["统计窗口", m.window],
      ["排序口径", m.sort_rule],
      ["精选池抓取（x-post-reader）", c.list],
      ["XHunt 破圈与额度", [c.xhunt, c.credits].filter(Boolean).join(" ")],
      ["外链核验", c.external_pages],
      ["未入榜 / 策展说明", c.omitted]
    ].filter(function (pair) { return !!pair[1]; });

    $("coverageBody").innerHTML = covItems.map(function (pair) {
      return '<div class="coverage-item"><h3>' + esc(pair[0]) + "</h3><p>" + esc(pair[1]) + "</p></div>";
    }).join("");

    $("mapSubtitle").textContent = "按主题聚合 " + counts.total + " 条热帖的信号、机会与风险，点击 #N 证据锚点可一键跳回对应原帖。";
    $("footerLine1").textContent =
      (m.title || "AI 热帖雷达") + " · 24h · 采集时间 " + (m.collected_at_utc || "—") + "（UTC）";
    $("footerLine2").textContent =
      "共 " + counts.total + " 条 · " + (counts.breakout || 0) + " 条破圈 · " + verifiedCount +
      " 条已一跳核验 · 所有链接来自真实抓取 · 指标不可得时标「不可得」，不做估算";
  }

  function updateFilterCounts(items) {
    var srcCounts = { "List 精选": 0, "破圈上升": 0 };
    var tierCounts = { "官方/作者一手": 0, "独立实测/反驳": 0, "二手整理": 0 };
    items.forEach(function (it) {
      if (srcCounts[it.source_label] != null) srcCounts[it.source_label] += 1;
      if (tierCounts[it.source_tier] != null) tierCounts[it.source_tier] += 1;
    });
    $("cnt-src-all").textContent = String(items.length);
    $("cnt-src-list").textContent = String(srcCounts["List 精选"]);
    $("cnt-src-breakout").textContent = String(srcCounts["破圈上升"]);
    $("cnt-tier-all").textContent = String(items.length);
    $("cnt-tier-first").textContent = String(tierCounts["官方/作者一手"]);
    $("cnt-tier-test").textContent = String(tierCounts["独立实测/反驳"]);
    $("cnt-tier-digest").textContent = String(tierCounts["二手整理"]);
  }

  function createRowHTML(it, idx, stage) {
    var isBreakout = it.source_label === "破圈上升";
    var sourceTag = isBreakout
      ? '<span class="tag-chip tag-breakout"><svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="#d5846b" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="23 6 13.5 15.5 8.5 10.5 1 18"></polyline><polyline points="17 6 23 6 23 12"></polyline></svg>破圈上升</span>'
      : '<span class="tag-chip tag-list"><svg width="11" height="11" viewBox="0 0 24 24" fill="#f3eef2" aria-hidden="true"><polygon points="12 5 20 19 4 19"></polygon></svg>List 精选</span>';

    var tierTag = '<span class="tag-chip tag-tier">' + esc(it.source_tier) + "</span>";
    var threadTag = it.thread ? '<span class="tag-chip tag-tier">长文/线程</span>' : "";
    var oneHopTag = it.verified_link
      ? '<span class="tag-chip tag-verified" title="' + esc(it.verified_note || "") + '">已一跳核验</span>'
      : "";
    var relaxTag = it.relax
      ? '<span class="tag-chip tag-relaxed">放宽：' + esc(it.relax) + "</span>"
      : "";

    var relatedBtns = (it.related_to || []).map(function (r) {
      return '<button type="button" class="anchor-jump" data-jump="' + r + '">关联 #' + r + "</button>";
    }).join("");

    var mt = it.metrics || {};
    var safeUrl = esc(it.url || "https://x.com");
    var shortTime = String(it.posted_at || "").replace(/\s*UTC\+8$/, "");

    var animClass = "";
    var animStyle = "";
    if (stage === 1) {
      if (idx < 5) {
        animClass = "anim-row-rise";
        animStyle = "animation-delay: " + (120 + idx * 35) + "ms;";
      } else {
        animClass = "anim-row-fade";
        animStyle = "animation-delay: " + (280 + (idx - 5) * 25) + "ms;";
      }
    }

    return (
      '<article class="feed-row ' + animClass + '" id="post-' + it.rank + '" style="' + animStyle + '">' +
        '<div class="row-rank">#' + it.rank + "</div>" +
        '<div class="row-main">' +
          '<div class="byline-row">' +
            '<span class="byline-author">@' + esc(it.author) + "</span>" +
            (it.author_name && it.author_name !== it.author ? "<span>(" + esc(it.author_name) + ")</span>" : "") +
            "<span>· " + esc(shortTime) + "</span>" +
            sourceTag + tierTag + threadTag + oneHopTag + relaxTag +
          "</div>" +
          '<a href="' + safeUrl + '" target="_blank" rel="noopener noreferrer" class="post-title">' + esc(it.summary) + "</a>" +
          '<div class="post-summary">' + esc(it.info_point) + relatedBtns + "</div>" +
        "</div>" +
        '<div class="row-engagement">' +
          "<span>赞 " + fmt(mt.likes) + "</span>" +
          "<span>转 " + fmt(mt.reposts) + "</span>" +
          "<span>评 " + fmt(mt.replies) + "</span>" +
          "<span>浏览 " + fmt(mt.views) + "</span>" +
        "</div>" +
        '<div class="row-action">' +
          '<a href="' + safeUrl + '" target="_blank" rel="noopener noreferrer" class="ext-btn">' +
            "<span>原帖直达</span>" +
            '<svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
              '<line x1="7" y1="17" x2="17" y2="7"></line>' +
              '<polyline points="7 7 17 7 17 17"></polyline>' +
            "</svg>" +
          "</a>" +
          '<span class="row-time">' + esc(shortTime) + "</span>" +
        "</div>" +
      "</article>"
    );
  }

  function renderFeed() {
    var d = state.data;
    if (!d) return;
    var allItems = d.items || [];
    var filtered = allItems.filter(function (it) {
      var okSrc = state.source === "all" || it.source_label === state.source;
      var okTier = state.tier === "all" || it.source_tier === state.tier;
      return okSrc && okTier;
    });

    var container = $("feedContainer");
    if (!allItems.length) {
      container.innerHTML = '<div class="empty-state">' + esc((d.meta && d.meta.empty_note) || "过去 24 小时社区平静") + "</div>";
      return;
    }
    if (!filtered.length) {
      container.innerHTML = '<div class="empty-state">当前筛选条件下暂无热帖，请切换筛选条件查看全部 ' + allItems.length + " 条热帖。</div>";
      return;
    }

    var html = "";
    if (state.source === "all" && state.tier === "all" && filtered.length > 10) {
      var s1 = filtered.slice(0, 10);
      var s2 = filtered.slice(10, 20);
      var s3 = filtered.slice(20);
      html += s1.map(function (it, i) { return createRowHTML(it, i, 1); }).join("");
      if (s2.length) {
        html += '<div class="stage-divider anim-rule">后续热帖 · 按互动降序</div>';
        html += s2.map(function (it, i) { return createRowHTML(it, i, 2); }).join("");
      }
      if (s3.length) {
        html += '<div class="stage-divider anim-rule">长尾热帖 · 按互动降序</div>';
        html += s3.map(function (it, i) { return createRowHTML(it, i, 3); }).join("");
      }
    } else {
      html += filtered.map(function (it, i) { return createRowHTML(it, i, 1); }).join("");
    }
    container.innerHTML = html;
  }

  function renderActionTextHTML(text) {
    var m = String(text || "").match(/^【([^】]+)】\s*(.*)$/);
    if (!m) return esc(text);
    var badge = m[1];
    var rest = m[2];
    var cls = "tag-chip tag-breakout";
    if (badge.indexOf("避坑") !== -1 || badge.indexOf("缓做") !== -1) {
      cls = "tag-chip tag-relaxed";
    } else if (badge.indexOf("Agent") !== -1 || badge.indexOf("科普") !== -1) {
      cls = "tag-chip tag-list";
    }
    return '<span class="' + cls + '">' + esc(badge) + "</span><span>" + esc(rest) + "</span>";
  }

  function renderMap(d) {
    var secs = d.sections || {};
    var keys = ["F", "A", "B", "C", "D", "E"];
    $("mapGrid").innerHTML = keys.map(function (k, idx) {
      var s = secs[k] || { title: k, paras: [] };
      var paras = s.paras || [];
      var isFeatured = k === "F";
      var allRefs = [];
      var bodyHTML = paras.length
        ? paras.map(function (p) {
            var refs = p.refs || [];
            var links = p.links || [];
            refs.forEach(function (r) {
              if (allRefs.indexOf(r) === -1) allRefs.push(r);
            });
            var refBtns = refs.map(function (r, ri) {
              return '<button type="button" class="map-anchor-link" data-jump="' + r + '" title="' + esc(links[ri] || "") + '">#' + r + "</button>";
            }).join("");
            if (isFeatured) {
              return '<div class="map-action-item">' + renderActionTextHTML(p.text) + refBtns + "</div>";
            }
            return "<div>" + esc(p.text) + refBtns + "</div>";
          }).join("")
        : "<div>今日无高信号进展。</div>";

      var chipsHTML = allRefs.map(function (r) {
        return '<button type="button" class="map-chip is-anchor" data-jump="' + r + '">#' + r + "</button>";
      }).join("");

      var cardCls = isFeatured ? "map-card anim-card map-card-featured" : "map-card anim-card";
      return (
        '<article class="' + cardCls + '" style="animation-delay: ' + (idx * 50) + 'ms;">' +
          '<h3 class="map-card-title">' + esc(k) + " " + esc(s.title) + "</h3>" +
          '<div class="map-card-body">' + bodyHTML + "</div>" +
          (chipsHTML ? '<div class="map-chips">' + chipsHTML + "</div>" : "") +
        "</article>"
      );
    }).join("");
  }

  function switchTab(targetTab) {
    var tabTrack = $("tabTrack");
    tabTrack.setAttribute("data-active", targetTab);
    document.querySelectorAll(".tab-btn").forEach(function (b) {
      var active = b.dataset.tab === targetTab;
      b.classList.toggle("active", active);
      b.setAttribute("aria-selected", active ? "true" : "false");
    });
    document.querySelectorAll(".tab-panel").forEach(function (p) {
      p.classList.toggle("active", p.id === "panel-" + targetTab);
    });
  }

  function resetFilters() {
    state.source = "all";
    state.tier = "all";
    document.querySelectorAll(".filter-pill[data-source]").forEach(function (b) {
      b.classList.toggle("active", b.dataset.source === "all");
    });
    document.querySelectorAll(".filter-pill[data-tier]").forEach(function (b) {
      b.classList.toggle("active", b.dataset.tier === "all");
    });
  }

  function jumpToRank(rank) {
    resetFilters();
    switchTab("feed");
    renderFeed();
    var targetRow = $("post-" + rank);
    if (!targetRow) return;
    targetRow.scrollIntoView({ behavior: "smooth", block: "center" });
    targetRow.classList.add("highlight-flash");
    setTimeout(function () { targetRow.classList.remove("highlight-flash"); }, 1500);
    if (history.replaceState) {
      history.replaceState(null, "", "#post-" + rank);
    }
  }

  function renderDateDropdown(idx) {
    var days = idx.days || [];
    $("dateDropdown").innerHTML = days.map(function (d) {
      var active = d.date === state.currentDate ? " active" : "";
      return (
        '<button type="button" class="date-option' + active + '" data-date="' + esc(d.date) + '">' +
          "<span>" + esc(d.date) + "</span><span>" + esc(d.count) + " 条</span>" +
        "</button>"
      );
    }).join("");
  }

  function loadDay(dateStr) {
    return getJSON(dateStr + ".json").then(function (d) {
      state.data = d;
      state.currentDate = dateStr;
      var total = (d.meta && d.meta.counts) ? d.meta.counts.total : (d.items || []).length;
      $("currentDateLabel").textContent = dateStr + " (" + total + " 条)";
      if (state.index) renderDateDropdown(state.index);
      resetFilters();
      renderHeader(d);
      updateFilterCounts(d.items || []);
      renderFeed();
      renderMap(d);

      var hashMatch = location.hash.match(/^#(?:post|item)-(\d+)$/);
      if (hashMatch) {
        jumpToRank(hashMatch[1]);
      } else if (new URLSearchParams(location.search).get("tab") === "map") {
        switchTab("map");
      }
    });
  }

  // Filter pill listeners
  document.querySelectorAll(".filter-pill[data-source]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      document.querySelectorAll(".filter-pill[data-source]").forEach(function (b) { b.classList.remove("active"); });
      btn.classList.add("active");
      state.source = btn.dataset.source;
      renderFeed();
    });
  });

  document.querySelectorAll(".filter-pill[data-tier]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      document.querySelectorAll(".filter-pill[data-tier]").forEach(function (b) { b.classList.remove("active"); });
      btn.classList.add("active");
      state.tier = btn.dataset.tier;
      renderFeed();
    });
  });

  // Tab switch listeners
  document.querySelectorAll(".tab-btn").forEach(function (btn) {
    btn.addEventListener("click", function () { switchTab(btn.dataset.tab); });
  });

  // Anchor jump delegation
  document.addEventListener("click", function (e) {
    var jumpBtn = e.target.closest("[data-jump]");
    if (jumpBtn) {
      e.preventDefault();
      jumpToRank(jumpBtn.getAttribute("data-jump"));
      return;
    }
    var dateOpt = e.target.closest(".date-option");
    if (dateOpt) {
      var targetDate = dateOpt.dataset.date;
      $("dateDropdown").classList.remove("open");
      $("dateToggleBtn").setAttribute("aria-expanded", "false");
      if (targetDate && targetDate !== state.currentDate) {
        loadDay(targetDate);
      }
      return;
    }
    if (!e.target.closest(".date-select-wrap")) {
      $("dateDropdown").classList.remove("open");
      $("dateToggleBtn").setAttribute("aria-expanded", "false");
    }
  });

  // Coverage panel toggle
  $("coverageToggleBtn").addEventListener("click", function () {
    var panel = $("coveragePanel");
    var collapsed = panel.classList.toggle("collapsed");
    $("coverageToggleBtn").textContent = collapsed ? "展开" : "收起";
    $("coverageToggleBtn").setAttribute("aria-expanded", collapsed ? "false" : "true");
  });

  $("scrollToMethodologyBtn").addEventListener("click", function () {
    var panel = $("coveragePanel");
    if (panel.classList.contains("collapsed")) {
      panel.classList.remove("collapsed");
      $("coverageToggleBtn").textContent = "收起";
      $("coverageToggleBtn").setAttribute("aria-expanded", "true");
    }
    panel.scrollIntoView({ behavior: "smooth", block: "center" });
  });

  // Date dropdown toggle
  $("dateToggleBtn").addEventListener("click", function (e) {
    e.stopPropagation();
    var isOpen = $("dateDropdown").classList.toggle("open");
    $("dateToggleBtn").setAttribute("aria-expanded", isOpen ? "true" : "false");
  });

  // Bootstrap
  getJSON("index.json").then(function (idx) {
    state.index = idx;
    var days = idx.days || [];
    if (!days.length) {
      $("observationText").textContent = "尚无历史日报数据，请先运行 python -m radar.run 生成首期数据。";
      return;
    }
    var qDate = new URLSearchParams(location.search).get("d");
    var startDate = (qDate && days.some(function (d) { return d.date === qDate; })) ? qDate : idx.latest;
    return loadDay(startDate);
  }).catch(function (err) {
    $("observationText").textContent = "数据加载失败：" + err.message;
  });
})();
