// DOM 元素
const navMenu = document.getElementById('navMenu');
const pageTitle = document.getElementById('pageTitle');
const contentFrame = document.getElementById('contentFrame');
const openNewWindowBtn = document.getElementById('openNewWindowBtn');
const toggleSidebarBtn = document.getElementById('toggleSidebarBtn');
const sidebar = document.querySelector('.sidebar');
const pageTabs = document.querySelector('.page-tabs');
const iframeContainer = document.getElementById('iframeContainer');
const frameLoading = document.getElementById('frameLoading');
const frameLoadingText = document.getElementById('frameLoadingText');
const commandBarRoot = document.getElementById('commandBar');
const commandInput = document.getElementById('commandInput');
const commandSuggestions = document.getElementById('commandSuggestions');
const commandStatus = document.getElementById('commandStatus');
const commandHelpBtn = document.getElementById('commandHelpBtn');

// 底部命令栏实例与外壳导航栈（iframe 会共享浏览器会话历史，单独维护栈避免 :back 回退到重复项）
let commandBar = null;
let navStack = [];

// 当前选中的菜单项和tab
let currentMenuItem = null;
let currentTabIndex = 0;

// iframe 加载状态：token 用于丢弃快速切换时的旧 load 事件
let frameLoadToken = 0;
let frameLoadTimer = null;
const FRAME_LOAD_TIMEOUT = 15000;

// 免登录访问令牌透传：地址栏仍可能临时携带 ?token=，
// 在外壳历史 URL 与 iframe 子页面 URL 中保留，避免子页被 303 到登录页；
// 服务端写入普通 Cookie 后会重定向到剥离 token 的干净 URL。
function shellToken() {
    // 仅透传地址栏实际携带的 token；干净地址不凭空把 sessionStorage 中的令牌写回 URL
    try {
        return new URLSearchParams(window.location.search).get('token') || '';
    } catch (e) {
        return '';
    }
}

function isLocalPageUrl(url) {
    if (typeof url !== 'string' || !url) { return false; }
    if (/^(?:[a-z][a-z0-9+.-]*:)?\/\//i.test(url)) {
        try {
            return new URL(url, window.location.href).origin === window.location.origin;
        } catch (e) {
            return false;
        }
    }
    return !/^[a-z][a-z0-9+.-]*:/i.test(url);
}

function withShellToken(url) {
    if (!isLocalPageUrl(url)) { return url; }
    const token = shellToken();
    if (!token || /[?&]token=/.test(url)) { return url; }
    return url + (url.indexOf('?') >= 0 ? '&' : '?') + 'token=' + encodeURIComponent(token);
}

function shellHistoryUrl(url) {
    const page = '?page=' + encodeURIComponent(url);
    const token = shellToken();
    return token ? '?token=' + encodeURIComponent(token) + '&' + page.slice(1) : page;
}

// 初始化函数
function init() {
    // 生成导航菜单
    generateNavMenu(true);

    // 添加导航事件监听器
    addNavEventListeners();

    // 监听子页面就绪：先显示 loading，等 iframe load 后再渲染
    if (contentFrame) {
        contentFrame.addEventListener('load', handleFrameLoad);
        contentFrame.addEventListener('load', handleFrameNavigation);
    }

    // 接收 iframe 内页面发起的外壳导航请求
    window.addEventListener('message', handleShellMessage);

    // 加载默认页面
    loadInitPage();

    // 添加新Tab页打开功能
    if (openNewWindowBtn) {
        openNewWindowBtn.addEventListener('click', function () {
            const currentUrl = contentFrame.src;
            if (currentUrl) {
                window.open(withShellToken(currentUrl), '_blank');
            }
        });
    }

    // 添加切换侧边栏功能
    if (toggleSidebarBtn && sidebar) {
        toggleSidebarBtn.addEventListener('click', handleNavToggleClick);
    }

    // 添加窗口大小变化事件监听器
    window.addEventListener('resize', handleResizeEvent);

    // 初始化底部命令栏
    initCommandBar();
}

/**
 * 初始化命令栏：将命令解析结果接入现有导航与历史记录逻辑
 */
function initCommandBar() {
    if (!window.CommandBar || !commandBarRoot || !commandInput || !commandSuggestions) {
        return;
    }
    commandBar = new window.CommandBar.CommandBar({
        root: commandBarRoot,
        input: commandInput,
        list: commandSuggestions,
        status: commandStatus,
        helpBtn: commandHelpBtn,
        menuConfig: menuConfig,
        onNavigate: function (entry) {
            navigateToEntry(entry, true);
        },
        onOpenUrl: function (url) {
            navigateFrame(url);
            pageTitle.textContent = '';
            if (pageTabs) {
                pageTabs.innerHTML = '';
                pageTabs.classList.add('hide');
            }
            history.pushState({ url: url, title: '' }, '', shellHistoryUrl(url));
            syncNavStack(url, '', null);
        },
        onBack: handleCommandBack
    });
}

/**
 * 维护外壳导航栈：回退时截断到目标页，前进时追加
 */
function syncNavStack(url, title, entry) {
    const idx = navStack.findIndex(function (item) { return item.url === url; });
    if (idx >= 0) {
        navStack = navStack.slice(0, idx + 1);
    } else {
        navStack.push({ url: url, title: title || '', entry: entry || null });
    }
}

/**
 * 处理 :back 命令：回退到上一个由外壳切换的页面
 */
function handleCommandBack() {
    if (navStack.length <= 1) {
        if (commandBar) {
            commandBar.setStatus('已经是第一个页面', 'error');
        }
        return;
    }
    navStack.pop();
    const prev = navStack[navStack.length - 1];
    if (prev.entry) {
        navigateToEntry(prev.entry, false);
    } else {
        navigateFrame(prev.url);
        pageTitle.textContent = '';
        if (pageTabs) {
            pageTabs.innerHTML = '';
            pageTabs.classList.add('hide');
        }
    }
    history.replaceState({ url: prev.url, title: prev.title }, '', shellHistoryUrl(prev.url));
    if (commandBar) {
        commandBar.setStatus('已返回：' + (prev.title || prev.url), 'success');
    }
}

/**
 * 按页面索引项切换页面（含导航高亮、子菜单展开与浏览器历史）
 * @param {Object} entry - buildPageIndex 生成的页面项
 * @param {boolean} pushHistory - 是否写入浏览器历史记录
 */
function navigateToEntry(entry, pushHistory, frameUrl) {
    if (!entry || !entry.menuItem) {
        return;
    }
    loadPage(entry.menuItem, entry.tabInfo, pushHistory, frameUrl);
    const navItem = document.querySelector(entry.navSelector);
    if (navItem) {
        updateActiveNavItem(navItem);
    }
}

/**
 * 按统一页面路径驱动外壳导航（用于 iframe 内页面请求跳转到其他工具）
 * @param {string} url - 形如 pages/xxx.html 或 pages/xxx.html?cwd=... 的页面路径
 * @param {boolean} pushHistory - 是否写入浏览器历史记录
 */
function navigateToUrl(url, pushHistory) {
    if (!url || !window.CommandBar) {
        return;
    }
    const qIndex = url.indexOf('?');
    const pagePath = qIndex >= 0 ? url.slice(0, qIndex) : url;
    const entries = window.CommandBar.buildPageIndex(menuConfig);
    const entry = window.CommandBar.findEntryByUrl(entries, pagePath);
    if (entry && entry.target === '_blank') {
        window.open(withShellToken(url), '_blank');
        return;
    }
    if (entry) {
        navigateToEntry(entry, pushHistory !== false, url);
    } else {
        navigateFrame(url);
        pageTitle.textContent = '';
        if (pageTabs) {
            pageTabs.innerHTML = '';
            pageTabs.classList.add('hide');
        }
        if (pushHistory !== false) {
            history.pushState({ url: url, title: '' }, '', shellHistoryUrl(url));
            syncNavStack(url, '', null);
        }
    }
}

/**
 * 同步外壳的菜单高亮、tabs、标题与 URL（不重复加载 iframe 已到达的页面）
 * @param {string} url - 形如 pages/xxx.html 的页面路径
 */
function syncShellFromFrame(url) {
    if (!url || !window.CommandBar) {
        return;
    }
    const qIndex = url.indexOf('?');
    const pagePath = qIndex >= 0 ? url.slice(0, qIndex) : url;
    const entries = window.CommandBar.buildPageIndex(menuConfig);
    const entry = window.CommandBar.findEntryByUrl(entries, pagePath);
    const menuItem = entry ? entry.menuItem : null;
    const hasTabs = !!(menuItem && menuItem.tabs && menuItem.tabs.length);
    const title = hasTabs ? '' : (menuItem ? menuItem.name : '');

    currentMenuItem = menuItem;
    currentTabIndex = entry && entry.tabInfo ? entry.tabInfo.index : 0;
    pageTitle.textContent = title;
    if (pageTabs) {
        if (hasTabs) {
            pageTabs.classList.remove('hide');
            updatePageTabs(menuItem);
        } else {
            pageTabs.innerHTML = '';
            pageTabs.classList.add('hide');
        }
    }
    const navItem = entry && entry.navSelector ? document.querySelector(entry.navSelector) : null;
    if (navItem) {
        updateActiveNavItem(navItem);
    } else {
        document.querySelectorAll('.nav-item a').forEach(item => item.classList.remove('active'));
    }
    history.pushState({
        url: url,
        title: title,
        menuItemId: menuItem ? menuItem.id : undefined,
        tabIndex: currentTabIndex
    }, title, shellHistoryUrl(url));
    syncNavStack(url, title, entry);
}

/**
 * 处理 iframe 内页面发起的导航消息（如首页「打开工具」卡片）
 * @param {MessageEvent} e - postMessage 事件
 */
function handleShellMessage(e) {
    const d = e.data;
    if (!d || d.source !== 'module' || d.type !== 'navigate') {
        return;
    }
    if (typeof d.url !== 'string' || d.url.indexOf('pages/') !== 0) {
        return;
    }
    if (contentFrame && e.source && e.source !== contentFrame.contentWindow) {
        return;
    }
    navigateToUrl(d.url, true);
}

/**
 * iframe 自身发生跳转时同步外壳菜单与 URL，避免菜单和地址栏滞后
 */
function handleFrameNavigation() {
    if (!contentFrame || !window.CommandBar || !window.CommandBar.normalizeFrameUrl) {
        return;
    }
    let url = null;
    try {
        const frameHref = contentFrame.contentWindow && contentFrame.contentWindow.location.href;
        url = window.CommandBar.normalizeFrameUrl(frameHref, window.location.href);
    } catch (e) {
        // 跨域页面无法读取 location，交由子页面 postMessage 通知
        return;
    }
    if (!url) {
        return;
    }
    const currentUrl = (history.state && history.state.url) || new URLSearchParams(window.location.search).get('page');
    if (url === currentUrl) {
        return;
    }
    syncShellFromFrame(url);
}

/**
 * 结束加载动画并展示 iframe 子页面
 * @param {number} token - 本次加载的唯一标识，用于忽略过期回调
 */
function finishFrameLoad(token) {
    if (token !== frameLoadToken) {
        return;
    }
    if (frameLoadTimer) {
        clearTimeout(frameLoadTimer);
        frameLoadTimer = null;
    }
    if (iframeContainer) {
        iframeContainer.classList.remove('loading');
    }
    if (frameLoading) {
        frameLoading.setAttribute('aria-busy', 'false');
    }
}

/**
 * iframe load 事件处理：确认子页面 DOM 就绪后再淡入展示
 */
function handleFrameLoad() {
    if (!iframeContainer || !iframeContainer.classList.contains('loading')) {
        return;
    }
    let ready = true;
    try {
        const doc = contentFrame.contentDocument;
        if (doc && doc.readyState !== 'complete') {
            ready = false;
        }
    } catch (e) {
        // 跨域页面无法读取 contentDocument，以 load 事件作为就绪依据
    }
    if (!ready) {
        return;
    }
    // 等待子页面完成首次绘制，避免淡入时闪白
    const token = frameLoadToken;
    requestAnimationFrame(function () {
        requestAnimationFrame(function () {
            finishFrameLoad(token);
        });
    });
}

/**
 * 加载 iframe 页面：先显示 loading 动画，等子页面 ready 后再渲染
 * @param {string} url - 目标页面地址
 */
function navigateFrame(url) {
    url = withShellToken(url);
    if (!iframeContainer || !frameLoading) {
        contentFrame.src = url;
        return;
    }
    const token = ++frameLoadToken;
    if (frameLoadTimer) {
        clearTimeout(frameLoadTimer);
        frameLoadTimer = null;
    }
    if (!url) {
        finishFrameLoad(token);
        return;
    }
    // 已展示同一页面时不重复加载，避免无谓闪烁
    if (contentFrame.getAttribute('src') === url && !iframeContainer.classList.contains('loading')) {
        return;
    }

    iframeContainer.classList.add('loading');
    frameLoading.setAttribute('aria-busy', 'true');
    if (frameLoadingText) {
        frameLoadingText.textContent = '正在加载页面…';
    }
    // 超时兜底：子页面长时间无响应时仍显示内容，避免永久遮罩
    frameLoadTimer = setTimeout(function () {
        finishFrameLoad(token);
    }, FRAME_LOAD_TIMEOUT);
    contentFrame.src = url;
}

/**
 * 处理窗口大小变化事件
 * @param {Event} e - 窗口大小变化事件对象
 */
function handleResizeEvent(e) {
    // 重新生成导航菜单，确保在宽度变化时使用正确的菜单样式
    generateNavMenu(true);
    // 重新添加导航事件监听器
    addNavEventListeners();
}

/**
 * 处理导航切换点击事件
 * @param {Event} e - 点击事件对象
 */
function handleNavToggleClick(e) {
    sidebar.classList.toggle('collapsed');
    // 重新生成导航菜单
    generateNavMenu();
    // 重新添加导航事件监听器
    addNavEventListeners();
}

// 生成展开状态的导航菜单
function generateExpandedNavMenu() {
    navMenu.innerHTML = '';

    menuConfig.forEach(item => {
        const li = document.createElement('li');
        li.className = 'nav-item';
        li.id = item.id;

        if (item.icon === undefined) {
            item.icon = '⚙️';
        }

        const a = document.createElement('a');
        a.id = `nav-${item.id}`;
        a.href = '#';
        a.dataset.url = item.url;
        a.dataset.title = item.name;
        if (item.children && item.children.length > 0) {
            a.innerHTML = `<span class="menu-content"><span>${item.icon}</span> ${item.name}</span> <span class="toggle-icon">▶</span>`;
        } else {
            a.innerHTML = `<span class="menu-content"><span>${item.icon}</span> ${item.name}</span>`;
        }

        li.appendChild(a);

        // 如果有子菜单
        if (item.children && item.children.length > 0) {
            const subMenu = document.createElement('ul');
            subMenu.className = 'sub-menu';

            item.children.forEach(child => {
                const childLi = document.createElement('li');
                childLi.className = 'nav-item';
                childLi.id = child.id;

                const childA = document.createElement('a');
                childA.href = '#';
                childA.dataset.url = child.url;
                childA.dataset.title = child.name;
                childA.textContent = child.name;

                // 添加点击事件
                childA.addEventListener('click', function (e) {
                    e.preventDefault();
                    loadPage(child);
                    updateActiveNavItem(this);
                });

                childLi.appendChild(childA);
                subMenu.appendChild(childLi);
            });

            li.appendChild(subMenu);

            // 添加展开/折叠功能
            a.addEventListener('click', function (e) {
                e.preventDefault();
                expandNavItems(a);
            });
        } else {
            // 没有子菜单的菜单项，直接加载页面
            a.addEventListener('click', function (e) {
                e.preventDefault();
                loadPage(item);
                updateActiveNavItem(this);
            });
        }

        navMenu.appendChild(li);
    });
}

// 展开/折叠导航项
function expandNavItems(target) {
    const subMenu = target.nextElementSibling;
    const toggleIcon = target.querySelector('.toggle-icon');
    if (subMenu) {
        subMenu.classList.toggle('open');
        if (toggleIcon) {
            if (subMenu.classList.contains('open')) {
                toggleIcon.style.transform = 'rotate(90deg)';
            } else {
                toggleIcon.style.transform = 'rotate(0deg)';
            }
        }
    }
}

// 生成折叠状态的导航菜单
function generateCollapsedNavMenu() {
    navMenu.innerHTML = '';

    menuConfig.forEach(item => {
        const li = document.createElement('li');
        li.className = 'nav-item';
        li.id = item.id;

        const a = document.createElement('a');
        a.href = '#';
        a.dataset.url = item.url;
        a.dataset.title = item.name;
        // 折叠态只显示图标：补全缺省图标，并加 title/aria-label 便于识别
        const icon = item.icon || '⚙️';
        a.title = item.name;
        a.setAttribute('aria-label', item.name);
        a.innerHTML = `<span class="menu-content"><span>${icon}</span></span>`;

        li.appendChild(a);

        // 如果有子菜单
        if (item.children && item.children.length > 0) {
            // 添加展开/折叠功能
            a.addEventListener('click', function (e) {
                sidebar.classList.toggle('collapsed');
                // 重新生成导航菜单
                generateNavMenu();
                // 重新添加导航事件监听器
                addNavEventListeners();
                // 模拟点击导航项，展开子菜单
                const navItem = document.querySelector(`#nav-${item.id}`);
                navItem.click();
            });
        } else {
            // 没有子菜单的菜单项，直接加载页面
            a.addEventListener('click', function (e) {
                e.preventDefault();
                loadPage(item);
                updateActiveNavItem(this);
            });
        }

        navMenu.appendChild(li);
    });
}

/**
 * 生成导航菜单
 * @param {boolean} isInitOrResize - 是否是初始化调用或窗口大小变化调用
 */
function generateNavMenu(isInitOrResize) {
    // 移动端由 CSS 媒体查询渲染为底部导航栏，不再强制折叠为图标栏
    if (sidebar && sidebar.classList.contains('collapsed')) {
        generateCollapsedNavMenu();
    } else {
        generateExpandedNavMenu();
    }
}

// 添加导航事件监听器
function addNavEventListeners() {
    // 事件监听器已在生成导航菜单时添加
}

// 加载默认页面
function loadInitPage(pushHistory) {
    // 获取当前URL参数；page 可能携带 ?cwd= 等页面参数，匹配菜单时剥离查询串
    const params = new URLSearchParams(window.location.search);
    const frameUrl = params.get('page');
    const qi = frameUrl ? frameUrl.indexOf('?') : -1;
    const currentUrl = qi >= 0 ? frameUrl.slice(0, qi) : frameUrl;
    const record = pushHistory !== false;

    if (currentUrl) {
        // 找到对应的导航项并激活
        let found = false;

        // 查找顶级菜单项
        for (const item of menuConfig) {
            if (item.url === currentUrl) {
                loadPage(item, undefined, record, frameUrl);
                const navItem = document.querySelector(`#nav-${item.id}`);
                if (navItem) {
                    updateActiveNavItem(navItem);
                }
                found = true;
                break;
            }

            // 查找子菜单项
            if (item.children) {
                for (const child of item.children) {
                    if (child.url === currentUrl) {
                        loadPage(child, undefined, record, frameUrl);
                        const navItem = document.querySelector(`#${child.id} a`);
                        if (navItem) {
                            updateActiveNavItem(navItem);
                        }
                        found = true;
                        break;
                    }

                    // 查找tab项
                    if (child.tabs) {
                        for (const [index, tab] of child.tabs.entries()) {
                            tab.index = index;
                            if (tab.url === currentUrl) {
                                loadPage(child, tab, record, frameUrl);
                                const navItem = document.querySelector(`#${child.id} a`);
                                if (navItem) {
                                    updateActiveNavItem(navItem);
                                }
                                found = true;
                                break;
                            }
                        }
                    }
                }
                if (found) break;
            }

            // 查找tab菜单项
            if (item.tabs) {
                for (const [index, tab] of item.tabs.entries()) {
                    tab.index = index;
                    if (tab.url === currentUrl) {
                        loadPage(item, tab, record, frameUrl);
                        const navItem = document.querySelector(`#${item.id} a`);
                        if (navItem) {
                            updateActiveNavItem(navItem);
                        }
                        found = true;
                        break;
                    }
                }
                if (found) break;
            }
        }

        if (!found) {
            // 如果没有找到对应的导航项，加载默认页面
            loadPage(menuConfig[0], undefined, record);
        }
    } else {
        // 如果没有指定页面，加载默认页面
        loadPage(menuConfig[0], undefined, record);
    }
}

// 加载页面
function loadPage(menuItem, tabInfo, pushHistory, frameUrl) {
    // 保存当前菜单项
    currentMenuItem = menuItem;
    currentTabIndex = 0;

    // 从menuItem获取url和title；frameUrl 可用于携带 ?cwd= 等页面参数
    let url = frameUrl || menuItem.url;
    let title = menuItem.name;
    const target = menuItem.target;

    // 检查菜单项是否有tabs配置
    if (menuItem && menuItem.tabs && menuItem.tabs.length > 0) {
        pageTabs.classList.remove('hide');
        title = "";
        // 如果菜单项没有配置url，使用第一个tab的url
        if (tabInfo) {
            url = tabInfo.url;
            currentTabIndex = tabInfo.index;
        } else if (!url && menuItem.tabs[0]) {
            url = menuItem.tabs[0].url;
            currentTabIndex = 0;
        }
        // 更新页面tabs
        updatePageTabs(menuItem);
    } else {
        // 清空tabs
        if (pageTabs) {
            pageTabs.innerHTML = '';
        }
        pageTabs.classList.add('hide');
    }

    // 更新页面标题
    pageTitle.textContent = title;

    if (target) {
        window.open(withShellToken(url), target);
    } else {
        // 加载 iframe（先显示 loading，子页面 ready 后再渲染）
        navigateFrame(url);
    }

    // 更新浏览器历史记录与外壳导航栈
    if (pushHistory !== false) {
        history.pushState({ url, title, menuItemId: menuItem?.id, tabIndex: currentTabIndex }, title, shellHistoryUrl(url));
        const entries = window.CommandBar ? window.CommandBar.buildPageIndex(menuConfig) : [];
        const qi = url.indexOf('?');
        const pagePath = qi >= 0 ? url.slice(0, qi) : url;
        const matched = window.CommandBar ? window.CommandBar.findEntryByUrl(entries, pagePath) : null;
        syncNavStack(url, title, matched);
    }
}

// 更新页面Tabs
function updatePageTabs(menuItem) {
    if (!pageTabs || !menuItem || !menuItem.tabs || menuItem.tabs.length === 0) {
        if (pageTabs) {
            pageTabs.innerHTML = '';
        }
        return;
    }

    // 清空现有tabs
    pageTabs.innerHTML = '';

    // 生成新的tabs
    menuItem.tabs.forEach((tab, index) => {
        const tabElement = document.createElement('div');
        tabElement.className = `page-tab ${index === currentTabIndex ? 'active' : ''}`;
        tabElement.textContent = tab.name;
        tabElement.dataset.index = index;
        tabElement.dataset.url = tab.url;
        tabElement.dataset.title = tab.name;

        // 添加点击事件
        tabElement.addEventListener('click', function () {
            const index = parseInt(this.dataset.index);
            const url = this.dataset.url;
            const title = this.dataset.title;

            // 更新当前tab索引
            currentTabIndex = index;

            // 更新tab激活状态
            document.querySelectorAll('.page-tab').forEach(t => t.classList.remove('active'));
            this.classList.add('active');

            // 加载页面（先显示 loading，子页面 ready 后再渲染）
            navigateFrame(url);
            // tab组件不需要展示标题
            pageTitle.textContent = "";

            // 更新浏览器历史记录
            history.pushState({
                url,
                title,
                menuItemId: menuItem.id,
                tabIndex: currentTabIndex
            }, title, shellHistoryUrl(url));
            const entries = window.CommandBar ? window.CommandBar.buildPageIndex(menuConfig) : [];
            const matched = window.CommandBar ? window.CommandBar.findEntryByUrl(entries, url) : null;
            syncNavStack(url, title, matched);
        });

        pageTabs.appendChild(tabElement);
    });
}

// 更新激活的导航项
function updateActiveNavItem(activeItem) {
    // 移除所有激活状态
    document.querySelectorAll('.nav-item a').forEach(item => {
        item.classList.remove('active');
    });

    // 添加激活状态
    activeItem.classList.add('active');

    // 如果是子菜单项，展开其父菜单
    const subMenu = activeItem.closest('.sub-menu');
    if (subMenu) {
        subMenu.classList.add('open');
    }
    // 如果是带 tab 的顶级菜单项，展开其子菜单并同步箭头方向
    const nextSubMenu = activeItem.nextElementSibling;
    if (nextSubMenu && nextSubMenu.classList.contains('sub-menu')) {
        nextSubMenu.classList.add('open');
        const toggleIcon = activeItem.querySelector('.toggle-icon');
        if (toggleIcon) {
            toggleIcon.style.transform = 'rotate(90deg)';
        }
    }
}

// 处理浏览器历史记录导航
window.addEventListener('popstate', function (e) {
    const url = (e.state && e.state.url) || new URLSearchParams(window.location.search).get('page');
    if (!url) {
        loadInitPage(false);
        return;
    }
    const entries = window.CommandBar ? window.CommandBar.buildPageIndex(menuConfig) : [];
    const entry = window.CommandBar ? window.CommandBar.findEntryByUrl(entries, url) : null;
    if (entry) {
        navigateToEntry(entry, false);
        syncNavStack(url, entry.name, entry);
        return;
    }
    // 非配置内 URL：按 URL 直接恢复
    syncNavStack(url, '', null);
    navigateFrame(url);
    pageTitle.textContent = '';
    if (pageTabs) {
        pageTabs.innerHTML = '';
        pageTabs.classList.add('hide');
    }
});

// 初始化
window.addEventListener('DOMContentLoaded', init);