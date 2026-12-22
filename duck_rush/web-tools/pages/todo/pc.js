/* ============================================================
 * Todo 管理工具 · PC 版（三栏：项目 / 任务 / 评论）
 * 纯前端，数据持久化于 localStorage（与移动版共享同一份数据）
 * ============================================================ */
(function () {
  "use strict";
  const S = window.TodoStore;
  const { uid, esc, timeAgo, fmtDate, initials, STATUS_META, PRIO_META, PROJECT_STATUS_META, SWATCHES, getProject, getTask } = S;

  let state = {
    projects: [], selectedProjectId: null, selectedTaskId: null,
    taskFilter: "all", taskPriority: "all", projectFilter: "all",
  };

  const $ = (sel, root = document) => root.querySelector(sel);
  const save = () => S.save(state.projects);

  /* ---------- 渲染：项目 ---------- */
  function renderProjects() {
    const list = $("#projectList");
    const q = ($("#projectSearch").value || "").trim().toLowerCase();
    const items = state.projects.filter((p) =>
      (!q || p.name.toLowerCase().includes(q)) &&
      (state.projectFilter === "all" || p.status === state.projectFilter)
    );

    list.innerHTML = items.length
      ? items.map((p) => {
          const done = p.tasks.filter((t) => t.status === "done").length;
          const ps = PROJECT_STATUS_META[p.status] || PROJECT_STATUS_META.active;
          return `
          <div class="project-item ${p.id === state.selectedProjectId ? "active" : ""} ${p.status === "archived" ? "is-archived" : ""}" data-id="${p.id}">
            <span class="project-swatch" style="background:${p.color}"></span>
            <div class="project-meta">
              <div class="project-name-row">
                <span class="project-name" data-rename-name="${p.id}" title="双击重命名">${esc(p.name)}</span>
                <span class="proj-status ${ps.cls}">${ps.label}</span>
              </div>
              <div class="project-sub">${p.tasks.length} 个任务 · ${done} 已完成</div>
            </div>
            <div class="project-actions">
              <button class="project-rename" data-rename="${p.id}" title="重命名项目">✎</button>
              <button class="project-del" data-del="${p.id}" title="删除项目">✕</button>
            </div>
          </div>`;
        }).join("")
      : `<div class="empty-state">没有匹配的项目</div>`;

    $("#projectCount").textContent = `${state.projects.length} 个项目`;
  }

  /* ---------- 渲染：任务 ---------- */
  function renderTasks() {
    const project = getProject(state.projects, state.selectedProjectId);
    const crumb = $("#taskCrumb");
    const list = $("#taskList");
    const progress = $("#taskProgress");
    const addBtn = $("#addTaskBtn");

    if (!project) {
      crumb.textContent = "未选择项目";
      addBtn.disabled = true; addBtn.style.opacity = 0.4;
      progress.innerHTML = "";
      list.innerHTML = `<div class="empty-state">从左侧选择一个项目开始 👈</div>`;
      return;
    }
    addBtn.disabled = false; addBtn.style.opacity = 1;
    crumb.textContent = project.name;

    const tasks = project.tasks.filter((t) =>
      (state.taskFilter === "all" || t.status === state.taskFilter) &&
      (state.taskPriority === "all" || t.priority === state.taskPriority)
    );
    const total = project.tasks.length;
    const done = project.tasks.filter((t) => t.status === "done").length;
    const pct = total ? Math.round((done / total) * 100) : 0;
    progress.innerHTML = `
      <div class="progress-bar"><div class="progress-fill" style="width:${pct}%"></div></div>
      <div class="progress-label">完成进度 ${done}/${total} · ${pct}%</div>`;

    if (!tasks.length) {
      const noFilter = state.taskFilter === "all" && state.taskPriority === "all";
      list.innerHTML = `<div class="empty-state">${noFilter ? "还没有任务，点右上角 ＋ 新建" : "没有符合条件的任务"}</div>`;
      return;
    }

    list.innerHTML = tasks.map((t) => {
      const m = STATUS_META[t.status], p = PRIO_META[t.priority] || PRIO_META.mid;
      return `
      <div class="task-card ${t.id === state.selectedTaskId ? "active" : ""}" data-id="${t.id}">
        <div class="task-top">
          <span class="task-status-dot" style="background:${m.dot}"></span>
          <span class="task-title ${t.status === "done" ? "done" : ""}">${esc(t.title)}</span>
          <span class="task-prio ${p.cls}">${p.label}</span>
          <button class="task-edit" data-edit="${t.id}" title="编辑任务">✎</button>
        </div>
        ${t.desc ? `<div class="task-desc">${esc(t.desc)}</div>` : ""}
        <div class="task-bottom">
          <span class="cmt-count">${t.comments.length}</span>
          ${t.due ? `<span class="due">${fmtDate(t.due)}</span>` : ""}
        </div>
      </div>`;
    }).join("");
  }

  /* ---------- 渲染：详情 / 评论 ---------- */
  function renderDetail() {
    const body = $("#detailBody");
    const project = getProject(state.projects, state.selectedProjectId);
    const task = project ? getTask(project, state.selectedTaskId) : null;
    $("#deleteTaskBtn").style.visibility = task ? "visible" : "hidden";
    $("#editTaskBtn").style.visibility = task ? "visible" : "hidden";

    if (!task) {
      body.innerHTML = `<div class="placeholder"><div class="big">🗒️</div><div>选择一个任务<br/>查看详情与评论</div></div>`;
      return;
    }
    body.innerHTML = `
      <div class="detail-title">${esc(task.title)}</div>
      <div class="detail-row">
        <select class="status-select" id="statusSelect">
          ${Object.entries(STATUS_META).map(([k, v]) => `<option value="${k}" ${k === task.status ? "selected" : ""}>${v.label}</option>`).join("")}
        </select>
        <span class="detail-meta">优先级：${(PRIO_META[task.priority] || PRIO_META.mid).label}</span>
        <span class="detail-meta">创建于 ${timeAgo(task.createdAt)}</span>
        ${task.due ? `<span class="detail-meta">截止：${fmtDate(task.due)}</span>` : ""}
      </div>
      <div class="detail-sec-title">描述</div>
      <div class="detail-desc-box">${task.desc ? esc(task.desc) : "（暂无描述）"}</div>

      <div class="detail-sec-title"><span>评论 · ${task.comments.length}</span></div>
      <div class="comment-list" id="commentList">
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
      </div>

      <div class="add-comment">
        <textarea id="commentInput" placeholder="写下评论…（Ctrl/⌘ + Enter 发送）"></textarea>
        <button class="btn btn-primary btn-block" id="commentSend">发表评论</button>
      </div>`;

    $("#statusSelect").addEventListener("change", (e) => {
      task.status = e.target.value;
      save(); renderTasks(); renderDetail(); renderProjects();
    });
    body.querySelectorAll("[data-cdel]").forEach((b) =>
      b.addEventListener("click", () => {
        task.comments = task.comments.filter((c) => c.id !== b.dataset.cdel);
        save(); renderDetail(); renderTasks();
      }));
    const send = () => {
      const ta = $("#commentInput");
      const text = ta.value.trim();
      if (!text) return;
      task.comments.push({ id: uid(), author: "我", text, createdAt: Date.now() });
      save(); renderDetail(); renderTasks();
    };
    $("#commentSend").addEventListener("click", send);
    $("#commentInput").addEventListener("keydown", (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key === "Enter") send();
    });
  }

  function renderAll() { renderProjects(); renderTasks(); renderDetail(); }

  /* ---------- 选择 ---------- */
  function selectProject(id) {
    if (state.selectedProjectId === id && state.selectedTaskId === null) return;
    state.selectedProjectId = id;
    state.selectedTaskId = null;
    renderAll();
  }
  function selectTask(id) {
    state.selectedTaskId = id;
    renderTasks(); renderDetail();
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
      save(); closeModal(); renderAll();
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
      save(); closeModal(); renderAll();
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
      save(); closeModal(); renderAll();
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
    $("#projectList").addEventListener("click", (e) => {
      const ren = e.target.closest("[data-rename]");
      if (ren) {
        e.stopPropagation();
        renameProject(getProject(state.projects, ren.dataset.rename));
        return;
      }
      const del = e.target.closest("[data-del]");
      if (del) {
        e.stopPropagation();
        const p = getProject(state.projects, del.dataset.del);
        if (p && confirm(`确定删除项目「${p.name}」？该操作不可恢复。`)) {
          state.projects = state.projects.filter((x) => x.id !== p.id);
          if (state.selectedProjectId === p.id) {
            state.selectedProjectId = state.projects[0]?.id || null;
            state.selectedTaskId = null;
          }
          save(); renderAll();
        }
        return;
      }
      const nameEl = e.target.closest("[data-rename-name]");
      if (nameEl && e.detail >= 2) {
        renameProject(getProject(state.projects, nameEl.dataset.renameName));
        return;
      }
      const item = e.target.closest(".project-item");
      if (item) selectProject(item.dataset.id);
    });
    $("#projectList").addEventListener("dblclick", (e) => {
      const nameEl = e.target.closest("[data-rename-name]");
      if (nameEl) {
        e.stopPropagation();
        renameProject(getProject(state.projects, nameEl.dataset.renameName));
        return;
      }
      const item = e.target.closest(".project-item");
      if (item) projectForm(getProject(state.projects, item.dataset.id));
    });
    $("#projectSearch").addEventListener("input", renderProjects);
    $("#projectFilter").addEventListener("click", (e) => {
      const chip = e.target.closest(".chip");
      if (!chip) return;
      state.projectFilter = chip.dataset.pfilter;
      $("#projectFilter").querySelectorAll(".chip").forEach((c) => c.classList.toggle("active", c === chip));
      renderProjects();
    });

    $("#taskFilter").addEventListener("click", (e) => {
      const chip = e.target.closest(".chip");
      if (!chip) return;
      state.taskFilter = chip.dataset.filter;
      $("#taskFilter").querySelectorAll(".chip").forEach((c) => c.classList.toggle("active", c === chip));
      renderTasks();
    });
    $("#prioFilter").addEventListener("click", (e) => {
      const chip = e.target.closest(".chip");
      if (!chip) return;
      state.taskPriority = chip.dataset.pfilter;
      $("#prioFilter").querySelectorAll(".chip").forEach((c) => c.classList.toggle("active", c === chip));
      renderTasks();
    });

    $("#taskList").addEventListener("click", (e) => {
      const editBtn = e.target.closest("[data-edit]");
      if (editBtn) {
        e.stopPropagation();
        taskForm(getTask(getProject(state.projects, state.selectedProjectId), editBtn.dataset.edit));
        return;
      }
      const card = e.target.closest(".task-card");
      if (!card) return;
      selectTask(card.dataset.id);
    });

    $("#addProjectBtn").addEventListener("click", () => projectForm(null));
    $("#addTaskBtn").addEventListener("click", () => taskForm(null));
    $("#editTaskBtn").addEventListener("click", () => {
      const task = getTask(getProject(state.projects, state.selectedProjectId), state.selectedTaskId);
      if (task) taskForm(task);
    });
    $("#deleteTaskBtn").addEventListener("click", () => {
      const project = getProject(state.projects, state.selectedProjectId);
      const task = project && getTask(project, state.selectedTaskId);
      if (task && confirm(`确定删除任务「${task.title}」？`)) {
        project.tasks = project.tasks.filter((t) => t.id !== task.id);
        state.selectedTaskId = null;
        save(); renderAll();
      }
    });

    $("#modeToggle").addEventListener("click", () => {
      try { localStorage.setItem(S.MODE_KEY, "mobile"); } catch (e) {}
      location.href = "mobile.html?mode=mobile";
    });

    document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeModal(); });
  }

  /* ---------- 启动 ---------- */
  function init() {
    initTheme();
    state.projects = S.load();
    state.selectedProjectId = state.projects[0]?.id || null;
    bindEvents();
    renderAll();
  }

  document.addEventListener("DOMContentLoaded", init);
})();
