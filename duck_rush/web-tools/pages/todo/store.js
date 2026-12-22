/* ============================================================
 * 共享数据层（PC 版与移动版共用）
 * HTTP 模式：读写 WSGI 接口 /api/wsgi/todo.py，与 duck-todo CLI 共享数据；
 * file:// 模式：回退 localStorage 并保留种子数据，便于离线直接打开。
 * ============================================================ */
window.TodoStore = (function () {
  "use strict";

  const API_URL = "/api/wsgi/todo.py";
  const STORAGE_KEY = "todo_app_v1";
  const THEME_KEY = "todo_theme";
  const MODE_KEY = "todo_mode";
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

  function seedData() {
    const now = Date.now();
    return [
      {
        id: uid(), name: "官网改版", color: "#7c5cff", status: "active", createdAt: now - 86400000 * 3,
        tasks: [
          {
            id: uid(), title: "梳理信息架构", desc: "整理现有栏目与用户路径，输出新的导航结构。",
            status: "done", priority: "high", due: now + 86400000 * 2, createdAt: now - 86400000 * 2,
            comments: [
              { id: uid(), author: "林晓", text: "已和运营对齐，去掉了「关于我们」二级页。", createdAt: now - 86400000 },
            ],
          },
          {
            id: uid(), title: "首页视觉稿", desc: "设计三版首页视觉，本周内评审。",
            status: "doing", priority: "high", due: now + 86400000, createdAt: now - 86400000,
            comments: [
              { id: uid(), author: "陈默", text: "主色建议用紫蓝渐变，和品牌一致。", createdAt: now - 3600000 * 5 },
              { id: uid(), author: "林晓", text: "收到，第二版就按这个走。", createdAt: now - 3600000 * 3 },
            ],
          },
          {
            id: uid(), title: "组件库搭建", desc: "基于设计稿落地基础组件（按钮、卡片、表单）。",
            status: "todo", priority: "mid", due: now + 86400000 * 4, createdAt: now - 3600000 * 20,
            comments: [],
          },
        ],
      },
      {
        id: uid(), name: "移动端 App", color: "#22d3ee", status: "active", createdAt: now - 86400000 * 2,
        tasks: [
          {
            id: uid(), title: "登录注册流程", desc: "支持手机号 + 验证码登录，含第三方授权。",
            status: "doing", priority: "mid", due: now + 86400000 * 3, createdAt: now - 86400000,
            comments: [{ id: uid(), author: "王宇", text: "微信授权回调地址需要后端配合。", createdAt: now - 3600000 }],
          },
          {
            id: uid(), title: "消息推送", desc: "接入推送服务，完成离线消息提醒。",
            status: "todo", priority: "low", due: null, createdAt: now - 3600000 * 10,
            comments: [],
          },
        ],
      },
      {
        id: uid(), name: "内部工具", color: "#34d399", status: "archived", createdAt: now - 86400000,
        tasks: [
          {
            id: uid(), title: "周报自动汇总", desc: "从各系统拉取数据，生成周报草稿。",
            status: "todo", priority: "low", due: null, createdAt: now - 3600000 * 6,
            comments: [],
          },
        ],
      },
    ];
  }

  const isRemote = () => location.protocol === "http:" || location.protocol === "https:";
  let saveQueue = Promise.resolve();

  // 首次加载同步读取服务端数据，保证 pc.js / mobile.js 的同步渲染无需改造
  function fetchProjectsSync() {
    const xhr = new XMLHttpRequest();
    xhr.open("GET", API_URL, false);
    xhr.send(null);
    if (xhr.status < 200 || xhr.status >= 300) throw new Error("HTTP " + xhr.status);
    const payload = JSON.parse(xhr.responseText);
    if (!payload || !payload.success) throw new Error((payload && payload.message) || "读取失败");
    return payload.data && payload.data.projects;
  }

  function writeLocal(projects) {
    try { localStorage.setItem(STORAGE_KEY, JSON.stringify(projects)); } catch (e) { console.warn("保存失败", e); }
  }

  function load() {
    if (isRemote()) {
      try {
        const remote = fetchProjectsSync();
        if (Array.isArray(remote) && remote.length > 0) {
          writeLocal(remote);
          return remote;
        }
      } catch (e) { console.warn("读取服务端待办失败，回退本地存储", e); }
    }
    let projects = [];
    try {
      const raw = localStorage.getItem(STORAGE_KEY);
      if (raw) projects = JSON.parse(raw);
    } catch (e) { console.warn("读取失败", e); }
    if (!Array.isArray(projects) || projects.length === 0) {
      projects = seedData();
      writeLocal(projects);
    }
    // 兼容旧数据：确保项目带 status 字段
    projects.forEach((p) => { if (!p.status) p.status = "active"; });
    return projects;
  }

  // 内存同步更新 + 串行异步落盘，避免阻塞 UI 或乱序覆盖
  function save(projects) {
    writeLocal(projects);
    if (!isRemote()) return;
    let snapshot;
    try { snapshot = JSON.stringify(projects); } catch (e) { return; }
    saveQueue = saveQueue.then(() =>
      fetch(API_URL, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ projects: JSON.parse(snapshot) }),
      }).then((res) => res.json()).then((payload) => {
        if (!payload || !payload.success) {
          throw new Error((payload && payload.message) || "保存失败");
        }
      })
    ).catch((err) => console.warn("同步待办到服务端失败", err));
  }

  const getProject = (projects, id) => projects.find((p) => p.id === id);
  const getTask = (project, tid) => (project ? project.tasks.find((t) => t.id === tid) : null);

  return {
    STORAGE_KEY, THEME_KEY, MODE_KEY, MOBILE_BREAKPOINT, SWATCHES,
    uid, esc, timeAgo, fmtDate, initials,
    STATUS_META, PRIO_META, PROJECT_STATUS_META,
    seedData, load, save, getProject, getTask,
  };
})();
