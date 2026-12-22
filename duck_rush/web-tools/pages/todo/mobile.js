/* ============================================================
 * Todo 管理工具 · 移动版（下钻：项目 → 任务 → 评论）
 * 纯前端，与 PC 版共享同一份 localStorage 数据
 * ============================================================ */
(function () {
  "use strict";
  const S = window.TodoStore;
  const { uid, esc, timeAgo, fmtDate, initials, STATUS_META, PRIO_META, PROJECT_STATUS_META, SWATCHES, getProject, getTask } = S;

  let state = {
    projects: [], view: "projects", selectedProjectId: null, selectedTaskId: null,
    taskFilter: "all", taskPriority: "all", projectFilter: "all", search: "",
  };

  const $ = (sel, root = document) => root.querySelector(sel);
  const view = $("#view");
  const save = () => S.save(state.projects);

  /* ---------- 导航 ---------- */
  function selectProject(id) { state.selectedProjectId = id; state.selectedTaskId = null; state.view = "tasks"; render(); }
  function selectTask(id) { state.selectedTaskId = id; state.view = "detail"; render(); }
  function goBack() {
    if (state.view === "detail") state.view = "tasks";
    else if (state.view === "tasks") state.view = "projects";
    render();
  }

  /* ---------- 渲染：项目列表 ---------- */
  function renderProjectsView() {
    const q = state.search.trim().toLowerCase();
    const items = state.projects.filter((p) =>
      (!q || p.name.toLowerCase().includes(q)) &&
      (state.projectFilter === "all" || p.status === state.projectFilter)
    );
    const ps = (k) => PROJECT_STATUS_META[k] || PROJECT_STATUS_META.active;
    return `
      <div class="search-wrap">
        <input type="search" id="searchInput" placeholder="搜索项目…" value="${esc(state.search)}" />
      </div>
      <div class="filter-strip" id="projFilter">
        <button class="chip ${state.projectFilter === "all" ? "active" : ""}" data-pf="all">全部</button>
        <button class="chip ${state.projectFilter === "active" ? "active" : ""}" data-pf="active">进行中</button>
        <button class="chip ${state.projectFilter === "archived" ? "active" : ""}" data-pf="archived">归档</button>
      </div>
      ${items.length ? items.map((p) => {
        const done = p.tasks.filter((t) => t.status === "done").length;
        const st = ps(p.status);
        return `
        <div class="proj-card ${p.status === "archived" ? "is-archived" : ""}" data-proj="${p.id}">
          <span class="proj-swatch" style="background:${p.color}"></span>
          <div class="proj-main">
            <div class="proj-name-row">
              <span class="proj-name">${esc(p.name)}</span>
              <span class="proj-status ${st.cls}">${st.label}</span>
            </div>
            <div class="proj-sub">${p.tasks.length} 个任务 · ${done} 已完成</div>
          </div>
          <div class="proj-actions">
            <button class="icon-btn" data-rename-proj="${p.id}" title="重命名">✎</button>
            <button class="icon-btn" data-edit-proj="${p.id}" title="编辑项目">⚙</button>
            <button class="icon-btn icon-del" data-del-proj="${p.id}" title="删除">🗑</button>
          </div>
        </div>`;
      }).join("") : `<div class="empty-state">没有匹配的项目</div>`}
    `;
  }

  /* ---------- 渲染：任务列表 ---------- */
  function renderTasksView() {
    const project = getProject(state.projects, state.selectedProjectId);
    if (!project) { state.view = "projects"; return render(); }
    const tasks = project.tasks.filter((t) =>
      (state.taskFilter === "all" || t.status === state.taskFilter) &&
      (state.taskPriority === "all" || t.priority === state.taskPriority)
    );
    return `
      <div class="filter-strip" id="statusFilter">
        <button class="chip ${state.taskFilter === "all" ? "active" : ""}" data-f="all">全部</button>
        <button class="chip ${state.taskFilter === "todo" ? "active" : ""}" data-f="todo">待办</button>
        <button class="chip ${state.taskFilter === "doing" ? "active" : ""}" data-f="doing">进行中</button>
        <button class="chip ${state.taskFilter === "done" ? "active" : ""}" data-f="done">已完成</button>
      </div>
      <div class="filter-strip" id="prioFilter">
        <button class="chip ${state.taskPriority === "all" ? "active" : ""}" data-pf="all">全部优先级</button>
        <button class="chip ${state.taskPriority === "high" ? "active" : ""}" data-pf="high">高</button>
        <button class="chip ${state.taskPriority === "mid" ? "active" : ""}" data-pf="mid">中</button>
        <button class="chip ${state.taskPriority === "low" ? "active" : ""}" data-pf="low">低</button>
      </div>
      ${tasks.length ? tasks.map((t) => {
        const m = STATUS_META[t.status], p = PRIO_META[t.priority] || PRIO_META.mid;
        return `
        <div class="task-card" data-task="${t.id}">
          <div class="task-top">
            <span class="task-dot" style="background:${m.dot}"></span>
            <span class="task-title ${t.status === "done" ? "done" : ""}">${esc(t.title)}</span>
            <span class="task-prio ${p.cls}">${p.label}</span>
            <button class="icon-btn" data-edit-task="${t.id}" title="编辑">✎</button>
          </div>
          ${t.desc ? `<div class="task-desc">${esc(t.desc)}</div>` : ""}
          <div class="task-foot">
            <span class="cmt">${t.comments.length} 条评论</span>
            ${t.due ? `<span>📅 ${fmtDate(t.due)}</span>` : ""}
          </div>
        </div>`;
      }).join("") : `<div class="empty-state">没有符合条件的任务</div>`}
    `;
  }

  /* ---------- 渲染：任务详情 + 评论 ---------- */
  function renderDetailView() {
    const project = getProject(state.projects, state.selectedProjectId);
    const task = project ? getTask(project, state.selectedTaskId) : null;
    if (!task) { state.view = "tasks"; return render(); }
    const m = STATUS_META[task.status];
    const p = PRIO_META[task.priority] || PRIO_META.mid;
    return `
      <div class="detail-title">${esc(task.title)}</div>
      <div class="detail-row">
        <span class="badge" style="background:${m.dot}22;color:${m.dot}">${m.label}</span>
        <span class="badge">优先级：${p.label}</span>
        <span class="badge">创建于 ${timeAgo(task.createdAt)}</span>
        ${task.due ? `<span class="badge">截止：${fmtDate(task.due)}</span>` : ""}
        <button class="icon-btn" data-edit-task="${task.id}" title="编辑" style="margin-left:auto">✎</button>
      </div>
      <div class="sec-title">描述</div>
      <div class="detail-desc">${task.desc ? esc(task.desc) : "（暂无描述）"}</div>

      <div class="sec-title">评论 · ${task.comments.length}</div>
      ${task.comments.length ? task.comments.map((c) => `
        <div class="comment">
          <div class="comment-avatar">${esc(initials(c.author))}</div>
          <div class="comment-body">
            <div class="comment-head">
              <span class="comment-author">${esc(c.author)}</span>
              <span class="comment-time">${timeAgo(c.createdAt)}</span>
              <button class="comment-del" data-cdel="${c.id}" title="删除">🗑</button>
            </div>
            <div class="comment-text">${esc(c.text)}</div>
          </div>
        </div>`).join("") : `<div class="empty-state">还没有评论</div>`}

      <div class="add-comment">
        <textarea id="commentInput" placeholder="写下评论…"></textarea>
        <button class="btn btn-primary btn-block" id="commentSend">发表评论</button>
      </div>
    `;
  }

  /* ---------- 总渲染 ---------- */
  function render() {
    const backBtn = $("#backBtn");
    const addBtn = $("#addBtn");
    const topTitle = $("#topTitle");
    const project = getProject(state.projects, state.selectedProjectId);

    backBtn.hidden = state.view === "projects";
    addBtn.hidden = state.view === "detail";

    if (state.view === "projects") {
      topTitle.textContent = "项目";
      view.innerHTML = renderProjectsView();
      bindProjectsView();
    } else if (state.view === "tasks") {
      topTitle.textContent = project ? project.name : "任务";
      view.innerHTML = renderTasksView();
      bindTasksView();
    } else {
      topTitle.textContent = "任务详情";
      view.innerHTML = renderDetailView();
      bindDetailView();
    }
  }

  /* ---------- 视图内事件绑定 ---------- */
  function bindProjectsView() {
    const si = $("#searchInput");
    if (si) si.addEventListener("input", (e) => { state.search = e.target.value; render(); });
    const pf = $("#projFilter");
    if (pf) pf.addEventListener("click", (e) => {
      const c = e.target.closest(".chip"); if (!c) return;
      state.projectFilter = c.dataset.pf;
      render();
    });
  }
  function bindTasksView() {
    const sf = $("#statusFilter");
    if (sf) sf.addEventListener("click", (e) => {
      const c = e.target.closest(".chip"); if (!c) return;
      state.taskFilter = c.dataset.f; render();
    });
    const pf = $("#prioFilter");
    if (pf) pf.addEventListener("click", (e) => {
      const c = e.target.closest(".chip"); if (!c) return;
      state.taskPriority = c.dataset.pf; render();
    });
  }
  function bindDetailView() {
    const task = getTask(getProject(state.projects, state.selectedProjectId), state.selectedTaskId);
    if (!task) return;
    view.querySelectorAll("[data-cdel]").forEach((b) =>
      b.addEventListener("click", () => {
        task.comments = task.comments.filter((c) => c.id !== b.dataset.cdel);
        save(); render();
      }));
    const send = () => {
      const ta = $("#commentInput"); const text = ta.value.trim();
      if (!text) return;
      task.comments.push({ id: uid(), author: "我", text, createdAt: Date.now() });
      save(); render();
    };
    const sb = $("#commentSend"); if (sb) sb.addEventListener("click", send);
    const ta = $("#commentInput"); if (ta) ta.addEventListener("keydown", (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key === "Enter") send();
    });
  }

  /* ---------- 列表点击委托 ---------- */
  view.addEventListener("click", (e) => {
    const rp = e.target.closest("[data-rename-proj]");
    if (rp) { e.stopPropagation(); renameProject(getProject(state.projects, rp.dataset.renameProj)); return; }
    const pe = e.target.closest("[data-edit-proj]");
    if (pe) { e.stopPropagation(); projectForm(getProject(state.projects, pe.dataset.editProj)); return; }
    const pd = e.target.closest("[data-del-proj]");
    if (pd) { e.stopPropagation(); deleteProject(pd.dataset.delProj); return; }
    const te = e.target.closest("[data-edit-task]");
    if (te) { e.stopPropagation(); taskForm(getTask(getProject(state.projects, state.selectedProjectId), te.dataset.editTask)); return; }
    const p = e.target.closest("[data-proj]");
    if (p) { selectProject(p.dataset.proj); return; }
    const t = e.target.closest("[data-task]");
    if (t) { selectTask(t.dataset.task); return; }
  });

  function deleteProject(id) {
    const p = getProject(state.projects, id);
    if (!p || !confirm(`确定删除项目「${p.name}」？该操作不可恢复。`)) return;
    state.projects = state.projects.filter((x) => x.id !== id);
    if (state.selectedProjectId === id) { state.selectedProjectId = null; state.selectedTaskId = null; state.view = "projects"; }
    save(); render();
  }

  /* ---------- 弹窗 ---------- */
  const mask = $("#modalMask");
  const modal = $("#modal");
  function openModal(html) { modal.innerHTML = html; mask.hidden = false; }
  function closeModal() { mask.hidden = true; modal.innerHTML = ""; }
  mask.addEventListener("click", (e) => { if (e.target === mask) closeModal(); });

  function projectForm(existing) {
    const p = existing || { name: "", desc: "", color: SWATCHES[0], status: "active" };
    openModal(`
      <h3>${existing ? "编辑项目" : "新建项目"}</h3>
      <div class="field">
        <label>项目名称</label>
        <input id="f-name" value="${esc(p.name)}" placeholder="例如：Q3 增长计划" />
      </div>
      <div class="field">
        <label>简介（可选）</label>
        <textarea id="f-desc" placeholder="一句话描述这个项目…">${esc(p.desc)}</textarea>
      </div>
      <div class="field-row">
        <div class="field">
          <label>状态</label>
          <select id="f-status-proj">
            ${Object.entries(PROJECT_STATUS_META).map(([k, v]) => `<option value="${k}" ${k === (p.status || "active") ? "selected" : ""}>${v.label}</option>`).join("")}
          </select>
        </div>
        <div class="field">
          <label>主题色</label>
          <div class="swatches">
            ${SWATCHES.map((c) => `<span class="swatch-opt ${c === p.color ? "sel" : ""}" style="background:${c}" data-color="${c}"></span>`).join("")}
          </div>
        </div>
      </div>
      <div class="modal-actions">
        <button class="btn-ghost-cancel" id="f-cancel">取消</button>
        <button class="btn btn-primary" id="f-save">${existing ? "保存" : "创建"}</button>
      </div>`);
    let color = p.color;
    modal.querySelectorAll(".swatch-opt").forEach((s) =>
      s.addEventListener("click", () => {
        modal.querySelectorAll(".swatch-opt").forEach((x) => x.classList.remove("sel"));
        s.classList.add("sel"); color = s.dataset.color;
      }));
    $("#f-cancel").addEventListener("click", closeModal);
    $("#f-save").addEventListener("click", () => {
      const name = $("#f-name").value.trim();
      if (!name) { $("#f-name").focus(); return; }
      const desc = $("#f-desc").value.trim();
      const status = $("#f-status-proj").value;
      if (existing) {
        existing.name = name; existing.desc = desc; existing.color = color; existing.status = status;
      } else {
        const np = { id: uid(), name, desc, color, status, createdAt: Date.now(), tasks: [] };
        state.projects.unshift(np);
        state.selectedProjectId = np.id;
      }
      save(); closeModal(); render();
    });
  }

  function renameProject(existing) {
    if (!existing) return;
    openModal(`
      <h3>重命名项目</h3>
      <div class="field">
        <label>新名称</label>
        <input id="f-name" value="${esc(existing.name)}" placeholder="输入新的项目名称" />
      </div>
      <div class="modal-actions">
        <button class="btn-ghost-cancel" id="f-details">编辑其他信息…</button>
        <span style="flex:1"></span>
        <button class="btn-ghost-cancel" id="f-cancel">取消</button>
        <button class="btn btn-primary" id="f-save">重命名</button>
      </div>`);
    const input = $("#f-name");
    input.focus(); input.select();
    const submit = () => {
      const name = input.value.trim();
      if (!name) { input.focus(); return; }
      existing.name = name;
      save(); closeModal(); render();
    };
    $("#f-save").addEventListener("click", submit);
    input.addEventListener("keydown", (e) => { if (e.key === "Enter") submit(); });
    $("#f-cancel").addEventListener("click", closeModal);
    $("#f-details").addEventListener("click", () => projectForm(existing));
  }

  function taskForm(existing) {
    const project = getProject(state.projects, state.selectedProjectId);
    if (!project) return;
    const t = existing || { title: "", desc: "", status: "todo", priority: "mid", due: null };
    const dueVal = t.due ? new Date(t.due).toISOString().slice(0, 10) : "";
    openModal(`
      <h3>${existing ? "编辑任务" : "新建任务"}</h3>
      <div class="field">
        <label>任务标题</label>
        <input id="f-title" value="${esc(t.title)}" placeholder="例如：完成接口联调" />
      </div>
      <div class="field">
        <label>描述（可选）</label>
        <textarea id="f-desc" placeholder="补充任务细节…">${esc(t.desc)}</textarea>
      </div>
      <div class="field-row">
        <div class="field">
          <label>状态</label>
          <select id="f-status">
            ${Object.entries(STATUS_META).map(([k, v]) => `<option value="${k}" ${k === t.status ? "selected" : ""}>${v.label}</option>`).join("")}
          </select>
        </div>
        <div class="field">
          <label>优先级</label>
          <select id="f-prio">
            ${Object.entries(PRIO_META).map(([k, v]) => `<option value="${k}" ${k === t.priority ? "selected" : ""}>${v.label}</option>`).join("")}
          </select>
        </div>
      </div>
      <div class="field">
        <label>截止日期（可选）</label>
        <input id="f-due" type="date" value="${dueVal}" />
      </div>
      <div class="modal-actions">
        <button class="btn-ghost-cancel" id="f-cancel">取消</button>
        <button class="btn btn-primary" id="f-save">${existing ? "保存" : "创建"}</button>
      </div>`);
    $("#f-cancel").addEventListener("click", closeModal);
    $("#f-save").addEventListener("click", () => {
      const title = $("#f-title").value.trim();
      if (!title) { $("#f-title").focus(); return; }
      const patch = {
        title,
        desc: $("#f-desc").value.trim(),
        status: $("#f-status").value,
        priority: $("#f-prio").value,
        due: $("#f-due").value ? new Date($("#f-due").value).getTime() : null,
      };
      if (existing) {
        Object.assign(existing, patch);
      } else {
        const nt = { id: uid(), createdAt: Date.now(), comments: [], ...patch };
        project.tasks.push(nt);
        state.selectedTaskId = nt.id;
      }
      save(); closeModal(); render();
    });
  }

  /* ---------- 主题 ---------- */
  function applyTheme(theme) {
    document.documentElement.setAttribute("data-theme", theme);
    const b = $("#themeToggle");
    if (b) b.textContent = theme === "light" ? "☀️" : "🌙";
    try { localStorage.setItem(S.THEME_KEY, theme); } catch (e) {}
  }
  function initTheme() {
    let theme = "dark";
    try { theme = localStorage.getItem(S.THEME_KEY) || "dark"; } catch (e) {}
    applyTheme(theme);
    $("#themeToggle").addEventListener("click", () => {
      const next = document.documentElement.getAttribute("data-theme") === "light" ? "dark" : "light";
      applyTheme(next);
      try { window.parent.postMessage({ source: "module", type: "theme", theme: next }, "*"); } catch (e) {}
    });
    // 跟随工作台外壳的主题切换
    window.addEventListener("message", (e) => {
      const d = e.data;
      if (d && d.source === "workbench" && d.type === "theme" && d.theme) applyTheme(d.theme);
    });
  }

  /* ---------- 事件 ---------- */
  function bindEvents() {
    $("#backBtn").addEventListener("click", goBack);
    $("#addBtn").addEventListener("click", () => {
      if (state.view === "projects") projectForm(null);
      else if (state.view === "tasks") taskForm(null);
    });
    $("#modeToggle").addEventListener("click", () => {
      try { localStorage.setItem(S.MODE_KEY, "pc"); } catch (e) {}
      location.href = "pc.html?mode=pc";
    });
    document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeModal(); });
  }

  /* ---------- 启动 ---------- */
  function init() {
    initTheme();
    state.projects = S.load();
    if (state.projects[0]) state.selectedProjectId = state.projects[0].id;
    bindEvents();
    render();
  }

  document.addEventListener("DOMContentLoaded", init);
})();
