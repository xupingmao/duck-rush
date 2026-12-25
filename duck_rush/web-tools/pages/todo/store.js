/* ============================================================
 * 共享数据层（PC 版与移动版共用）
 * 唯一数据源：WSGI 接口 /api/wsgi/todo.py，与 duck-todo CLI
 * 共享 ~/.duck-rush/data/duck-todo/todos.json；不使用浏览器本地存储。
 * 需要以 HTTP 模式启动（duck-todo / duck-server）。
 * ============================================================ */
window.TodoStore = (function () {
  "use strict";

  const API_URL = "/api/wsgi/todo.py";
  const MOBILE_BREAKPOINT = 768;
  const SWATCHES = ["#7c5cff", "#22d3ee", "#34d399", "#f59e0b", "#f43f5e", "#a78bfa"];

  const uid = () => Date.now().toString(36) + Math.random().toString(36).slice(2, 7);
  const esc = (s) =>
    String(s == null ? "" : s)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");

  function timeAgo(ts) {
    const d = Date.now() - ts;
    const m = 60000, h = 3600000, day = 86400000;
    if (d < m) return "刚刚";
    if (d < h) return Math.floor(d / m) + " 分钟前";
    if (d < day) return Math.floor(d / h) + " 小时前";
    if (d < day * 7) return Math.floor(d / day) + " 天前";
    return new Date(ts).toLocaleDateString("zh-CN");
  }
  function fmtDate(ts) {
    if (!ts) return "";
    const d = new Date(ts);
    return `${d.getMonth() + 1}月${d.getDate()}日`;
  }
  function initials(name) {
    if (!name) return "?";
    return name.trim().slice(0, 2).toUpperCase();
  }

  const STATUS_META = {
    todo: { label: "待办", color: "var(--todo)", dot: "#f59e0b" },
    doing: { label: "进行中", color: "var(--doing)", dot: "#38bdf8" },
    done: { label: "已完成", color: "var(--done)", dot: "#34d399" },
  };
  const PRIO_META = {
    high: { label: "高", cls: "prio-high" },
    mid: { label: "中", cls: "prio-mid" },
    low: { label: "低", cls: "prio-low" },
  };
  const PROJECT_STATUS_META = {
    active: { label: "进行中", cls: "proj-active" },
    archived: { label: "归档", cls: "proj-archived" },
  };

  const isRemote = () => location.protocol === "http:" || location.protocol === "https:";

  function showError(message) {
    let banner = document.getElementById("todoErrorBanner");
    if (!banner) {
      banner = document.createElement("div");
      banner.id = "todoErrorBanner";
      banner.style.cssText = "position:fixed;top:12px;left:50%;transform:translateX(-50%);z-index:9999;" +
        "max-width:90vw;padding:10px 16px;border-radius:8px;background:#dc2626;color:#fff;" +
        "font:14px/1.5 sans-serif;box-shadow:0 6px 20px rgba(0,0,0,.25);";
      document.body.appendChild(banner);
    }
    banner.textContent = message;
    banner.style.display = "block";
  }

  function clearError() {
    const banner = document.getElementById("todoErrorBanner");
    if (banner) banner.style.display = "none";
  }

  // 首次加载同步读取服务端数据，保证 pc.js / mobile.js 的同步渲染无需改造
  function fetchProjectsSync() {
    if (!isRemote()) {
      throw new Error("请通过 duck-todo 启动 HTTP 服务后访问本页面");
    }
    const xhr = new XMLHttpRequest();
    xhr.open("GET", API_URL, false);
    xhr.send(null);
    if (xhr.status < 200 || xhr.status >= 300) {
      throw new Error("读取服务端待办失败（HTTP " + xhr.status + "）");
    }
    let payload;
    try { payload = JSON.parse(xhr.responseText); } catch (e) {
      throw new Error("服务端返回了非法数据");
    }
    if (!payload || !payload.success) {
      throw new Error((payload && payload.message) || "读取失败");
    }
    if (!payload.data || !Array.isArray(payload.data.projects)) {
      throw new Error("服务端返回的项目数据格式不正确");
    }
    return payload.data.projects;
  }

  function load() {
    try {
      const projects = fetchProjectsSync();
      clearError();
      return projects;
    } catch (e) {
      showError("无法读取待办数据：" + e.message + "。请确认已通过 duck-todo 启动服务。");
      return [];
    }
  }

  // 串行异步落盘，避免连续编辑时请求乱序覆盖
  let saveQueue = Promise.resolve();
  function save(projects) {
    if (!isRemote()) {
      showError("无法保存待办：请通过 duck-todo 启动 HTTP 服务后访问本页面");
      return Promise.reject(new Error("HTTP 模式不可用"));
    }
    let snapshot;
    try { snapshot = JSON.stringify(projects); } catch (e) {
      showError("保存待办失败：数据无法序列化");
      return Promise.reject(e);
    }
    saveQueue = saveQueue.then(() =>
      fetch(API_URL, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ projects: JSON.parse(snapshot) }),
      }).then((res) => res.json()).then((payload) => {
        if (!payload || !payload.success) {
          throw new Error((payload && payload.message) || "保存失败");
        }
        clearError();
      })
    ).catch((err) => {
      console.error("同步待办到服务端失败", err);
      showError("保存待办失败：" + err.message + "。请刷新页面确认服务端数据。");
    });
    return saveQueue;
  }

  const getProject = (projects, id) => projects.find((p) => p.id === id);
  const getTask = (project, tid) => (project ? project.tasks.find((t) => t.id === tid) : null);

  return {
    MOBILE_BREAKPOINT, SWATCHES,
    uid, esc, timeAgo, fmtDate, initials,
    STATUS_META, PRIO_META, PROJECT_STATUS_META,
    load, save, getProject, getTask, showError, clearError,
  };
})();
