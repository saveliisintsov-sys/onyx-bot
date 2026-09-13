// Хардкод удален: стартуем строго с 0, реальный баланс подтягивается с сервера (/api/user)
let currentStars = parseInt(localStorage.getItem('onyx_stars')) || 0;
let isSpinning = false;
let fastSpinEnabled = localStorage.getItem('onyx_fast_spin') === 'true';
let animationFrameId;
let isSubscribed = false;
let freeSpinAvailable = localStorage.getItem('onyx_free_spin_available') !== 'false';
let nextFreeSpinTime = parseInt(localStorage.getItem('onyx_next_free_spin')) || 0;

// Кэш-бюст для статики: iOS Telegram WebView агрессивно кэширует PNG и может
// возвращать устаревшие/404-картинки. Меняйте это значение при обновлении
// ассетов, чтобы все <img> принудительно перезапрашивались с новым URL.
const ASSET_VERSION = '1.0.5';


// ============================================================
// DAILY STREAK + REFERRAL ENGINE — state & milestones
// ============================================================
let currentStreakDays = 0;
let currentInviteCount = 0;
let currentReferralInviteLink = "";
let currentReferralMilestonesClaimed = [];

const REFERRAL_MILESTONES = [
    { id: 1,  requiredInvites: 1,  starsReward: 50,  icon: "🥉", label: "1 друг" },
    { id: 3,  requiredInvites: 3,  starsReward: 150, icon: "🥈", label: "3 друга" },
    { id: 5,  requiredInvites: 5,  starsReward: 300, icon: "🥇", label: "5 друзей" },
    { id: 10, requiredInvites: 10, starsReward: 500, icon: "👑", label: "10 друзей" },
    { id: 25, requiredInvites: 25, starsReward: 1000, icon: "💎", label: "25 друзей" },
    { id: 50, requiredInvites: 50, starsReward: 2000, icon: "🌟", label: "50 друзей" },
];
// ==========================================
// TELEGRAM MINI APP: Auto-expand to full-screen on launch
// ==========================================
try {
    if (window.Telegram && window.Telegram.WebApp) {
        // Expand to fill the full viewport (fallback for all TG versions)
        window.Telegram.WebApp.expand();
        // Request fullscreen mode (wrapped check for older TG clients)
        if (window.Telegram?.WebApp?.requestFullscreen) {
            window.Telegram.WebApp.requestFullscreen();
        }
    }
} catch (e) {
    /* Fullscreen API may not be available on all clients — silently ignore */
}

function updateSpinUI() {
    const spinBtn = document.getElementById('spin-btn');
    const spinTimer = document.getElementById('spin-timer');
    
    if (freeSpinAvailable) {
        spinBtn.innerHTML = 'БЕСПЛАТНО';
        spinTimer.style.display = 'none';
    } else {
        spinBtn.innerHTML = `
            <span style="margin-right: 20px;">КРУТИТЬ</span>
            <span>150</span>
            <div class="star-container" style="margin-left: 5px;">
                <div class="star-pulse-ring"></div>
                <img src="telegram_star.png?v=${ASSET_VERSION}" class="spin-star-icon" alt="Stars">
            </div>
        `;
        spinTimer.style.display = 'block';
    }
}

function updateTimerDisplay() {
    const rouletteTimerEl = document.getElementById('roulette-timer');
    const spinTimerEl = document.getElementById('spin-timer');
    
    const now = Date.now();
    const timeLeft = nextFreeSpinTime - now;
    
    if (timeLeft <= 0) {
        freeSpinAvailable = true;
        localStorage.setItem('onyx_free_spin_available', 'true');
        updateSpinUI();
        if (rouletteTimerEl) rouletteTimerEl.innerText = 'Бесплатно!';
        if (spinTimerEl) spinTimerEl.style.display = 'none';
    } else {
        const hours = Math.floor(timeLeft / (1000 * 60 * 60));
        const minutes = Math.floor((timeLeft % (1000 * 60 * 60)) / (1000 * 60));
        const seconds = Math.floor((timeLeft % (1000 * 60)) / 1000);
        
        const timeStr = 
            String(hours).padStart(2, '0') + ':' + 
            String(minutes).padStart(2, '0') + ':' + 
            String(seconds).padStart(2, '0');
            
        if (spinTimerEl) {
            spinTimerEl.innerText = timeStr;
            spinTimerEl.style.display = 'block';
        }
        if (rouletteTimerEl) {
            rouletteTimerEl.innerText = timeStr;
        }
    }
}

function updateTimer() {
    if (freeSpinAvailable) {
        const rouletteTimerEl = document.getElementById('roulette-timer');
        if (rouletteTimerEl) rouletteTimerEl.innerText = 'Бесплатно!';
        return;
    }
    updateTimerDisplay();
}

setInterval(updateTimer, 1000);

document.addEventListener('DOMContentLoaded', () => {
    updateSpinUI();
    updateTimer();
});

// ==========================================
// СИНХРОНИЗАЦИЯ БАЛАНСА С СЕРВЕРОМ (/api/user)
// ==========================================
function getUserId() {
    try {
        const tg = window.Telegram && window.Telegram.WebApp;
        // Тестовый ID, если зашли через браузер вне Telegram
        return (tg && tg.initDataUnsafe && tg.initDataUnsafe.user && tg.initDataUnsafe.user.id) || 123456789;
    } catch (e) {
        return 123456789;
    }
}
// Сырые (подписанные) initData от Telegram WebApp — его отправляем в заголовке
// X-Telegram-Init-Data, чтобы бэкенд мог проверить HMAC-подпись и достать user_id.
// В браузере вне Telegram (демо-режим) вернёт пустую строку.
function getInitData() {
    // Приоритет: официальное поле WebApp.initData.
    // Fallback: парсим initData напрямую из URL (hash #tgWebAppData=... или query ?tgWebAppData=...).
    // Это критично для iOS Telegram Mini App, где SDK иногда не успевает проставить
    // window.Telegram.WebApp.initData к моменту первого fetch, либо initData приходит
    // ТОЛЬКО во fragment URL. Без initData бэкенд отвечает 401/400 -> "Сервер недоступен".
    try {
        const tg = window.Telegram && window.Telegram.WebApp;
        if (tg && typeof tg.initData === 'string' && tg.initData.length) {
            return tg.initData;
        }
        // fallback 1: fragment (iOS передаёт initData после #tgWebAppData=)
        const raw = (window.location.hash || '').replace(/^#/, '');
        if (raw.indexOf('tgWebAppData=') === 0) {
            return decodeURIComponent(raw.slice('tgWebAppData='.length));
        }
        // fallback 2: query-параметр
        const qParams = new URLSearchParams(window.location.search);
        const qData = qParams.get('tgWebAppData');
        if (qData) return qData;
    } catch (e) {
        /* ignore */
    }
    return '';
}

// Сообщаем Telegram, что приложение готово, и раскрываем его на весь экран.
// Без ready() iOS-WebView может держать окно в свёрнутом виде, а часть запросов делать до инициализации.
try {
    if (window.Telegram && window.Telegram.WebApp) {
        if (typeof window.Telegram.WebApp.ready === 'function') window.Telegram.WebApp.ready();
        if (typeof window.Telegram.WebApp.expand === 'function') window.Telegram.WebApp.expand();
        if (typeof window.Telegram.WebApp.disableVerticalSwipes === 'function') window.Telegram.WebApp.disableVerticalSwipes();
    }
} catch (e) {
    /* ignore */
}

// Базовые заголовки для всех запросов к /api/*.
// Бэкенд (security.get_current_user) требует заголовок X-Telegram-Init-Data;
// без него (или с пустым initData на iOS) все /api/* отвечают 422/401/400,
// из-за чего UI показывал "Сервер недоступен".
function apiHeaders(extra) {
    const headers = {
        'X-Telegram-Init-Data': getInitData(),
        'Accept': 'application/json',
    };
    if (extra) Object.assign(headers, extra);
    return headers;
}

// Единая обёртка над fetch: всегда шлёт заголовок авторизации,
// корректно разбирает ответы FastAPI ({status,message} ИЛИ {detail}) и вместо
// "Сервер недоступен" показывает КОНКРЕТНУЮ причину (401 авторизация / 400 лимит / 5xx).
async function apiFetch(path, options) {
    const opts = Object.assign({}, options || {});
    opts.headers = apiHeaders((options && options.headers) || {});

    let response;
    try {
        response = await fetch(path, opts);
    } catch (e) {
        // Сетевая ошибка (нет связи, TLS, CORS-блок на iOS) — это единственный случай,
        // когда честно уместно показать "Сервер недоступен".
        const err = new Error('Сервер недоступен. Проверьте соединение.');
        err.status = 0;
        err.isNetwork = true;
        throw err;
    }

    // Разбираем JSON-ответ (FastAPI отдаёт {status,message} для своих ошибок
    // и {detail} для HTTPException/422).
    let data = null;
    try {
        data = await response.json();
    } catch (e) {
        data = null;
    }

    let message = null;
    if (data && typeof data === 'object') {
        if (typeof data.message === 'string') message = data.message;
        else if (typeof data.detail === 'string') message = data.detail;
        else if (Array.isArray(data.detail)) {
            message = data.detail.map(function (d) { return (d && d.msg) ? d.msg : ''; }).filter(Boolean).join('; ') || null;
        }
    }

    if (!response.ok) {
        const err = new Error(message || ('Ошибка сервера (HTTP ' + response.status + ')'));
        err.status = response.status;
        err.data = data;
        throw err;
    }
    if (data && message) data.message = message;
    return data;
}

// Загружает актуальный баланс из БД через GET /api/user и обновляет UI.
// attempts — число попыток: используется с задержкой после оплаты инвойса,
// т.к. хэндлер successful_payment на бэкенде может обработаться чуть позже.
async function loadUserBalance(attempts) {
    const maxAttempts = attempts || 1;
    const userId = getUserId();

    for (let attempt = 0; attempt < maxAttempts; attempt++) {
        try {
            const data = await apiFetch('/api/user?user_id=' + userId, { method: 'GET' });

            if (data && data.status === 'success' && data.user && typeof data.user.balance !== 'undefined') {
                currentStars = Number(data.user.balance) || 0;
                localStorage.setItem('onyx_stars', String(currentStars));
                if (typeof updateStarsDisplay === 'function') {
                    updateStarsDisplay();
                }
                console.log('Баланс синхронизирован с сервера:', currentStars);
                return currentStars;
            }
        } catch (e) {
            console.warn('Не удалось получить баланс с сервера:', e);
        }
        // Ждем перед следующей попыткой (кроме последней)
        if (attempt < maxAttempts - 1) {
            await new Promise(resolve => setTimeout(resolve, 1200));
        }
    }
    return null;
}
window.loadUserBalance = loadUserBalance;

const IMAGE_MAP = {
    'candycane_nft.png': 'candycane_nft.png',
    'tama_gadget_nft.png': 'tama_gadget_nft.png',
    'valentine_box_nft.png': 'valentine_box_nft.png',
    'snake_box_nft.png': 'snake_box_nft.png',
    'snoop_cigar_nft.png': 'snoop_cigar_nft.png',
    'evil_eye_nft.png': 'evil_eye_nft.png',
    'diamond_ring_nft.png': 'diamond_ring_nft.png',
    'signet_ring_nft.png': 'diamond_ring_nft.png',
    'telegram_star.png': 'telegram_star.png',
    'lucky_ticket.png': 'telegram_star.png'
};

// Вспомогательная функция для получения прямого пути к картинке
function getImageUrl(iconPath) {
    if (!iconPath) return '';

    // Фактическое имя PNG: виртуальные ключи (lucky_ticket.png, signet_ring_nft.png)
    // маппятся на реальные файлы в IMAGE_MAP.
    const fileName = IMAGE_MAP[iconPath] || iconPath;

    // Любой абсолютный URL (http/https/data/blob/...) — отдаём как есть.
    if (/^[a-z][a-z0-9+.-]*:/i.test(fileName)) {
        return fileName;
    }

    // Кэш-бюст: единый HELPER добавляет root-relative слэш и ?v=...
    // foo.png -> /foo.png?v=1.0.5, чтобы iOS WebView тянул свежий файл
    // вместо закэшированного 404/устаревшей картинки.
    const prefix = fileName.startsWith('/') ? '' : '/';
    const sep = fileName.indexOf('?') !== -1 ? '&' : '?';
    return prefix + fileName + sep + 'v=' + ASSET_VERSION;
}

// ==========================================
// IMAGE LOADER (Вместо Lottie)
// ==========================================
function loadAnimationAsset(containerId, iconPath, fallbackUrl = '', isModal = false) {
    const container = document.getElementById(containerId);
    if (!container) return;

    const imageSrc = getImageUrl(iconPath || fallbackUrl);

    // Вставляем чистую PNG картинку
    container.innerHTML = `<img src="${imageSrc}" style="width: 100%; height: 100%; object-fit: contain;" alt="gift" onerror="console.error('Ошибка загрузки:', this.src)">`;
}

// ==========================================
// НАСТРОЙКИ СЛАЙДЕРА-РУЛЕТКИ (V2)
// ==========================================
let trackItems = []; 
const ITEM_WIDTH = 180;
let currentTrackPosition = 0;

let sectors = []; 
let loadedImagesCount = 0;
let totalImagesToLoad = 0;

let resourcesLoaded = false;
const loadingDelay = 2000; 
let currentMode = 'standard';

const shopProducts = [
    { id: 'luck_doubler', name: 'Удвоитель удачи', price: 150, description: 'Шанс выигрыша х2 на 1 час', iconPath: '', fallbackEmoji: '🔮' }
];

const WHEEL_MODES = {
    standard: {
        price: 50,
        sectors: [
            { type: 'stars', value: 10, label: '+10 Stars', iconPath: 'telegram_star.png', emoji: '⭐' },
            { type: 'nft', value: 1, label: 'Candy Cane', iconPath: 'candycane_nft.png', emoji: '🍬' },
            { type: 'stars', value: 50, label: '+50 Stars', iconPath: 'telegram_star.png', emoji: '⭐' },
            { type: 'ticket', value: 1, label: 'Lucky Ticket', iconPath: 'lucky_ticket.png', emoji: '🎫' },
            { type: 'stars', value: 2, label: '+2 Stars', iconPath: 'telegram_star.png', emoji: '⭐' },
            { type: 'nft', value: 1, label: 'Valentine Box', iconPath: 'valentine_box_nft.png', emoji: '💝' },
            { type: 'stars', value: 100, label: '+100 Stars', iconPath: 'telegram_star.png', emoji: '⭐' },
            { type: 'nft', value: 1, label: 'Snoop Cigar', iconPath: 'snoop_cigar_nft.png', emoji: '🚬' },
            { type: 'nft', value: 1, label: 'Snake Box', iconPath: 'snake_box_nft.png', emoji: '🎁' },
            { type: 'nft', value: 1, label: 'Evil Eye', iconPath: 'evil_eye_nft.png', emoji: '👁️' },
            { type: 'nft', value: 1, label: 'Diamond Ring', iconPath: 'diamond_ring_nft.png', emoji: '💍' },
            { type: 'nft', value: 1, label: 'Signet Ring', iconPath: 'signet_ring_nft.png', emoji: '💍' },
            { type: 'stars', value: 5, label: '+5 Stars', iconPath: 'telegram_star.png', emoji: '⭐' },
            { type: 'ticket', value: 1, label: 'Lucky Ticket', iconPath: 'lucky_ticket.png', emoji: '🎫' },
            { type: 'stars', value: 25, label: '+25 Stars', iconPath: 'telegram_star.png', emoji: '⭐' },
            { type: 'nft', value: 1, label: 'Tama Gadget', iconPath: 'tama_gadget_nft.png', emoji: '👾' }
        ]
    },
};

// ==========================================
// ИНИЦИАЛИЗАЦИЯ И ЗАГРУЗКА
// ==========================================
async function initReactor() {
    try {
        sectors = WHEEL_MODES[currentMode].sectors;
        totalImagesToLoad = sectors.length;
        
        buildTrack(); 
        loadResources();
        renderShop();
        
        setTimeout(() => {
            resourcesLoaded = true;
            hideSplashScreen();
        }, loadingDelay);

        setTimeout(updateNavLens, 50);
    } catch (error) {
        console.error("Ошибка инициализации:", error);
    }
}

function loadResources() {
    let checkAndStart = () => {
        if (loadedImagesCount === totalImagesToLoad) {
            hideSplashScreen();
        }
    };

    sectors.forEach((sector) => {
        if (!sector.iconPath) {
            loadedImagesCount++;
            checkAndStart();
            return;
        }
        const img = new Image();
        const rawUrl = (sector.iconPath.endsWith('.tgs') || sector.iconPath.endsWith('.json')) 
                       ? (sector.fallbackImage || sector.iconPath) 
                       : sector.iconPath;
        img.src = getImageUrl(rawUrl); // через единый кэш-бюст-хелпер
        img.onload = () => {
            loadedImagesCount++;
            checkAndStart();
        };
        img.onerror = () => {
            loadedImagesCount++;
            checkAndStart();
        };
    });
}

function hideSplashScreen() {
    setTimeout(checkDailyReward, 1000); // Check daily reward after splash
    if (resourcesLoaded && loadedImagesCount === totalImagesToLoad) {
        const splash = document.getElementById('splash-screen');
        if (splash) splash.classList.add('hidden');
        idleAnimation();
    }
}

// ==========================================
// ЛОГИКА АТМОСФЕРНОГО СЛАЙДЕРА РУЛЕТКИ
// ==========================================
function buildTrack() {
    const track = document.getElementById('roulette-track');
    if (!track) return;
    track.innerHTML = '';
    trackItems = [];

    // Настраиваем контейнер ленты
    track.style.display = 'flex';
    track.style.alignItems = 'center';
    track.style.height = '180px'; // Подстроено под сетку

    const numSectors = sectors.length;
    const repetitions = 35; // Сколько раз повторяем предметы

    for (let r = 0; r < repetitions; r++) {
        sectors.forEach((sector) => {
            const el = document.createElement('div');
            el.className = 'roulette-item';

            // Жестко задаем размеры
            el.style.width = ITEM_WIDTH + 'px';
            el.style.height = '180px';
            el.style.display = 'flex';
            el.style.alignItems = 'center';
            el.style.justifyContent = 'center';
            el.style.flexShrink = '0';

            // --- ДОБАВЛЯЕМ ОБЫЧНУЮ PNG КАРТИНКУ ВМЕСТО LOTTIE ---
            const img = document.createElement('img');
            img.src = getImageUrl(sector.iconPath); // через единый кэш-бюст-хелпер
            img.style.width = '100px';  // Размер подарка в ленте
            img.style.height = '100px';
            img.style.objectFit = 'contain';
            
            el.appendChild(img);
            // ----------------------------------------------------

            track.appendChild(el);
            trackItems.push(el);
        });
    }
}

function updateTrack(positionX) {
    const track = document.getElementById('roulette-track');
    if (!track) return;
    
    // Pin to GPU with translate3d
    const translateX = 180 - positionX - (ITEM_WIDTH / 2);
    track.style.transform = `translate3d(${translateX}px, 0, 0)`;

    // Avoid layout thrashing during high-speed spinning:
    // Only update opacities if we are near the end of the spin or idle,
    // otherwise the constant blur/opacity updates per frame kill the GPU.
    const isHighSpeed = isSpinning && (Math.abs(currentTrackPosition - positionX) > 20 || true); // just skip or do minimal

    trackItems.forEach((item, i) => {
        const distFromCenter = Math.abs(i * ITEM_WIDTH - positionX);
        
        // Fast path for spinning to avoid blur recalculation thrashing
        if (isSpinning) {
            if (item.style.filter !== 'none') item.style.filter = 'none';
            if (item.style.opacity !== '1') item.style.opacity = '1';
            return;
        }
        
        if (distFromCenter > 75) {
            const blurVal = Math.min((distFromCenter - 75) * 0.08, 8);
            const opacityVal = Math.max(1 - (distFromCenter - 75) * 0.012, 0.3);
            item.style.filter = `blur(${blurVal}px)`;
            item.style.opacity = opacityVal.toString();
        } else {
            item.style.filter = `blur(0px)`;
            item.style.opacity = '1';
        }
    });
}

let lastIdleTime = performance.now();
function idleAnimation(now) {
    if (!now) now = performance.now();
    const dt = now - lastIdleTime;
    lastIdleTime = now;

    if (!isSpinning && trackItems.length > 0) {
        // Drift speed: ~24px per second (0.4px per 16.6ms)
        const driftAmount = 24 * (dt / 1000);
        currentTrackPosition += driftAmount;
        
        const numSectors = sectors.length;
        const cycleWidth = numSectors * ITEM_WIDTH;
        const basePos = 5 * cycleWidth;
        
        if (currentTrackPosition >= basePos + cycleWidth) {
            currentTrackPosition -= cycleWidth;
        }
        
        updateTrack(currentTrackPosition);
    }
    animationFrameId = requestAnimationFrame(idleAnimation);
}

let modalActionType = "subscribe";

function openModalWindow(title, desc, btnText, actionType, sectorOrUrl = null) {
    document.getElementById('modal-title').innerText = title;
    document.getElementById('modal-desc').innerHTML = desc;
    document.getElementById('modal-btn').innerText = btnText;
    modalActionType = actionType;
    
    const modalImage = document.getElementById('modal-image');
    if (modalImage) {
        let imgContainer = modalImage.parentElement;
        
        // Удаляем устаревшие элементы Lottie
        const oldAnim = document.getElementById('modal-anim-container');
        if (oldAnim) oldAnim.remove();
        const oldAnimWrapper = document.getElementById('modal-anim-wrapper');
        if (oldAnimWrapper) oldAnimWrapper.remove();
        
        // Извлекаем название и прогоняем через getImageUrl
        let iconPath = null;
        if (typeof sectorOrUrl === 'string') {
            iconPath = sectorOrUrl;
        } else if (sectorOrUrl && typeof sectorOrUrl === 'object') {
            iconPath = sectorOrUrl.iconPath;
        }

        const imageUrl = getImageUrl(iconPath);

        if (imageUrl) {
            modalImage.style.display = '';
            modalImage.src = imageUrl;
            modalImage.classList.add('show');
            
            // Плавный анимационный импульс
            modalImage.classList.remove('impulse');
            void modalImage.offsetWidth;
            modalImage.classList.add('impulse');
            
            modalImage.onerror = () => { modalImage.style.display = 'none'; };
            
            if (typeof triggerConfetti === 'function') {
                triggerConfetti(imgContainer);
            }
        } else {
            modalImage.classList.remove('show');
            modalImage.style.display = 'none';
        }
    }
    
    document.getElementById('modal-window').classList.add('open');
}

function triggerConfetti(container) {
    const createBurst = () => {
        const burst = document.createElement('div');
        burst.className = 'confetti-container';
        const colors = ['#ff007a', '#00ffa6', '#c084fc', '#ffd700', '#ffffff'];
        
        for (let i = 0; i < 20; i++) {
            const particle = document.createElement('div');
            particle.className = 'confetti-particle';
            
            const angle = Math.random() * Math.PI * 2;
            const velocity = 50 + Math.random() * 100;
            const tx = Math.cos(angle) * velocity + 'px';
            const ty = Math.sin(angle) * velocity + 'px';
            
            particle.style.setProperty('--ctx', tx);
            particle.style.setProperty('--cty', ty);
            
            const size = 3 + Math.random() * 4;
            particle.style.width = size + 'px';
            particle.style.height = size + 'px';
            particle.style.background = colors[Math.floor(Math.random() * colors.length)];
            
            // Random shapes
            if (Math.random() > 0.5) {
                particle.style.borderRadius = '0';
                particle.style.transform = 'rotate(' + (Math.random() * 360) + 'deg)';
            }
            
            burst.appendChild(particle);
        }
        
        container.appendChild(burst);
        setTimeout(() => burst.remove(), 1000);
    };

    setTimeout(createBurst, 0);
    setTimeout(createBurst, 200);
    setTimeout(createBurst, 400);
}


function closeModalWindow() {
    document.getElementById('modal-window').classList.remove('open');
}

function handleModalAction() {
    if (modalActionType === "claim_daily_reward") {
        currentStars += 50;
        localStorage.setItem('onyx_stars', currentStars);
        localStorage.setItem('onyx_last_daily_claim', new Date().getTime().toString());
        if (typeof updateStarsDisplay === 'function') updateStarsDisplay();
        closeModalWindow();
    } else if (modalActionType === "subscribe") {
        // Открытие ссылки в новой вкладке
        window.open('https://t.me/onyx_reactor_channel', '_blank');
        
        // Обновление состояния подписки
        isSubscribed = true;
        
        // Начисление награды
        currentStars += 15;
        document.getElementById('stars-value').innerText = currentStars.toLocaleString('ru-RU');
        
        // Поиск и обновление кнопки задания "Подписка"
        const subscribeBtn = document.querySelector('.tasks-list .btn-task-action');
        if (subscribeBtn) {
            subscribeBtn.innerText = "Готово";
            subscribeBtn.style.background = "rgba(0, 255, 166, 0.2)";
            subscribeBtn.style.color = "#00ffa6";
            subscribeBtn.style.border = "0.5px solid #00ffa6";
        }
        
        closeModalWindow();
        
        // Вызов подтверждения подписки в красивом окне через 400мс
        setTimeout(() => {
            openModalWindow("ПОДТВЕРЖДЕНО", "Вы успешно подписались на канал и получили +15 Stars! Рулетка разблокирована.", "ОТЛИЧНО", "close");
        }, 400);
    } else {
        closeModalWindow();
    }
}

function checkSubscription() {
    return isSubscribed;
}

function performSubscribeTask(btn) {
    if (isSubscribed) {
        openModalWindow("СТАТУС", "Вы уже подписаны на канал ONYX!", "ЗАКРЫТЬ", "close");
        return;
    }
    isSubscribed = true;
    currentStars += 15;
    document.getElementById('stars-value').innerText = currentStars.toLocaleString('ru-RU');
    if (btn) {
        btn.innerText = "Готово";
        btn.style.background = "rgba(0, 255, 166, 0.2)";
        btn.style.color = "#00ffa6";
        btn.style.border = "0.5px solid #00ffa6";
    }
    openModalWindow("ПОДПИСКА", "🔥 Подписка подтверждена! Получено +15 Stars.", "ОТЛИЧНО", "close");
}

async function startReactor() { // 1. ДОБАВЛЕН async!
    // Вызов тактильного отклика Telegram Haptic Feedback
    try {
        if (window.Telegram && window.Telegram.WebApp && window.Telegram.WebApp.HapticFeedback) {
            window.Telegram.WebApp.HapticFeedback.impactOccurred('medium');
        }
    } catch (e) {
        console.warn("Haptic feedback failed or not inside Telegram:", e);
    }

    if (isSpinning) return;
    
    // Проверка подписки перед запуском рулетки
    if (!checkSubscription()) {
        openModalWindow("ВНИМАНИЕ", "Подпишись на наш канал, чтобы крутить!", "Перейти к каналу", "subscribe");
        return;
    }
    
    let price = 150;
    if (freeSpinAvailable) {
        price = 0;
    }
    
    // Сервер является источником правды по балансу.
    // НЕ блокируем платный прокрут из-за устаревшего локального баланса:
    // если звёзд реально не хватает, бэкенд вернёт ошибку, которую мы покажем выше.

    isSpinning = true; // Блокируем сразу, чтобы не накликали 10 раз

    // 2. ПОЛУЧАЕМ ID И ОТПРАВЛЯЕМ ЗАПРОС НА БЭКЕНД
    const tg = window.Telegram?.WebApp;
    const userId = tg?.initDataUnsafe?.user?.id || 123456789; // Тестовый ID, если зашли через браузер

    const endpoint = freeSpinAvailable ? '/api/spin/free' : '/api/spin/paid';
    let serverData;

    try {
        serverData = await apiFetch(endpoint, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ user_id: userId })
        });
    } catch (error) {
        console.error('Ошибка соединения с бэкендом:', error);
        isSpinning = false;
        // apiFetch уже собрал конкретную причину (401 авторизация / 400 лимит / 422 / сеть).
        // Показываем её вместо пустого "Сервер недоступен".
        let errMsg = 'Сервер недоступен';
        if (error && error.status === 0) {
            errMsg = error.message; // сеть/TLS/CORS — "Сервер недоступен. Проверьте соединение."
        } else if (error && error.status) {
            errMsg = error.message || ('Ошибка сервера (HTTP ' + error.status + ')');
            if (error.status === 401) {
                errMsg = 'Ошибка авторизации. Закройте и снова откройте игру из Telegram.';
            }
        }
        openModalWindow('ОШИБКА', errMsg, 'ЗАКРЫТЬ', 'close');
        return; // Прерываем крутку, если бэкенд не пустил
    }

    if (serverData.status !== 'success') {
        isSpinning = false;
        openModalWindow('ОШИБКА', serverData.message || 'Не удалось выполнить прокрут', 'ЗАКРЫТЬ', 'close');
        return;
    }

    // 3. Бэкенд одобрил! Синхронизируем локальный баланс с ответом сервера
    if (typeof serverData.new_balance !== 'undefined' && serverData.new_balance !== null) {
        currentStars = serverData.new_balance;
    } else {
        // Если сервер не вернул баланс, списываем визуально
        currentStars -= price;
    }
    if (typeof updateStarsDisplay === 'function') {
        updateStarsDisplay();
    } else {
        document.getElementById('stars-value').innerText = currentStars.toLocaleString('ru-RU');
    }
    
    if (freeSpinAvailable) {
        freeSpinAvailable = false;
        nextFreeSpinTime = Date.now() + 24 * 60 * 60 * 1000;
        localStorage.setItem('onyx_free_spin_available', 'false');
        localStorage.setItem('onyx_next_free_spin', nextFreeSpinTime.toString());
        updateSpinUI();
        updateTimer();
    }
    
    trackItems.forEach(item => {
        const inner = item.querySelector('.roulette-item-inner');
        if (inner) inner.style.transform = 'translate3d(0, 0px, 0)';
    });
    const currentSectors = WHEEL_MODES[currentMode].sectors;
    const numSectors = currentSectors.length;
    
    // 4. СВЯЗЫВАЕМ ОТВЕТ СЕРВЕРА С РУЛЕТКОЙ
    let targetSectorIndex = 0; 
    
    if (serverData.reward_type === 'nft_gift') {
        // Сервер сказал, что выпал NFT. Если он прислал конкретный подарок —
        // крутим ровно на его сектор, иначе выбираем случайный NFT-сектор.
        const nftIndexes = currentSectors
            .map((s, idx) => ({ type: s.type, iconPath: s.iconPath, index: idx }))
            .filter(s => s.type === 'nft');

        let matchedNftIndex = -1;
        if (serverData.nft && serverData.nft.icon_path) {
            const exact = nftIndexes.filter(s => s.iconPath === serverData.nft.icon_path);
            if (exact.length > 0) {
                matchedNftIndex = exact[Math.floor(Math.random() * exact.length)].index;
            }
        }

        if (matchedNftIndex !== -1) {
            // Крутим на сектор выпавшего NFT (карточка покажет его в модалке)
            targetSectorIndex = matchedNftIndex;
        } else if (nftIndexes.length > 0) {
            // Fallback: случайная картинка NFT на колесе
            const randomNft = nftIndexes[Math.floor(Math.random() * nftIndexes.length)];
            targetSectorIndex = randomNft.index;
        }
    } else {
        // Утешительный приз — звезды. Ищем сектора с type === 'stars'
        const starIndexes = currentSectors
            .map((s, idx) => ({ type: s.type, value: s.value, index: idx }))
            .filter(s => s.type === 'stars');
            
        // Пытаемся найти сектор, где value (например, 50) совпадает с тем, что выдал сервер (serverData.amount)
        const exactMatch = starIndexes.filter(s => s.value === serverData.amount);
        
        if (exactMatch.length > 0) {
            // Если есть точное совпадение (например, сервер выдал 50 и есть сектор на 50)
            const randomExact = exactMatch[Math.floor(Math.random() * exactMatch.length)];
            targetSectorIndex = randomExact.index;
        } else if (starIndexes.length > 0) {
            // Если бэкенд выдал нестандартное число (например, 15), крутим на любой сектор со звездами
            const randomStar = starIndexes[Math.floor(Math.random() * starIndexes.length)];
            targetSectorIndex = randomStar.index;
        }
    }
    
    if (targetSectorIndex === -1) targetSectorIndex = 0; // Защита от ошибок
    
    // Оставляем твою красивую математику анимации без изменений
    const spinRepetitions = 15;
    const startPositionX = currentTrackPosition;
    
    const currentIndex = Math.round(startPositionX / ITEM_WIDTH);
    const targetIndex = currentIndex + (spinRepetitions * numSectors) + targetSectorIndex - (currentIndex % numSectors);
    
    const targetPositionX = targetIndex * ITEM_WIDTH;
    const distanceToTravel = targetPositionX - startPositionX;

    const startTime = performance.now();
    const duration = 5200;

    function customRouletteEase(t) {
        if (t < 0.5) {
            return 4 * t * t * t;
        } else {
            let p = (t - 0.5) * 2;
            const c4 = (2 * Math.PI) / 3;
            let elastic = p === 0 ? 0 : p === 1 ? 1 : Math.pow(2, -10 * p) * Math.sin((p * 10 - 0.75) * c4) + 1;
            return 0.5 + 0.5 * elastic;
        }
    }

    // Сохрани serverData куда-нибудь глобально, чтобы в функции 
    // завершения анимации ты мог показать модалку с текстом: serverData.message
    window.lastSpinResult = serverData;

    function animateWheel(now) {
        const elapsed = now - startTime;
        const progress = Math.min(elapsed / duration, 1);
        
        const easedProgress = customRouletteEase(progress);
        currentTrackPosition = startPositionX + distanceToTravel * easedProgress;

        updateTrack(currentTrackPosition);
        const currentSectorIndexForHaptic = Math.floor((currentTrackPosition + ITEM_WIDTH / 2) / ITEM_WIDTH);
        if (typeof window.lastHapticSector === 'undefined') window.lastHapticSector = currentSectorIndexForHaptic;
        if (window.lastHapticSector !== currentSectorIndexForHaptic) {
            window.lastHapticSector = currentSectorIndexForHaptic;
            try {
                if (window.Telegram && window.Telegram.WebApp && window.Telegram.WebApp.HapticFeedback) {
                    window.Telegram.WebApp.HapticFeedback.selectionChanged();
                }
            } catch (e) {}
        }


        if (progress < 1) {
            requestAnimationFrame(animateWheel);
        } else {
            const baseRepetition = 5;
            currentTrackPosition = (baseRepetition * numSectors + targetSectorIndex) * ITEM_WIDTH;
            isSpinning = false;
            updateTrack(currentTrackPosition);
        const currentSectorIndexForHaptic = Math.floor((currentTrackPosition + ITEM_WIDTH / 2) / ITEM_WIDTH);
        if (typeof window.lastHapticSector === 'undefined') window.lastHapticSector = currentSectorIndexForHaptic;
        if (window.lastHapticSector !== currentSectorIndexForHaptic) {
            window.lastHapticSector = currentSectorIndexForHaptic;
            try {
                if (window.Telegram && window.Telegram.WebApp && window.Telegram.WebApp.HapticFeedback) {
                    window.Telegram.WebApp.HapticFeedback.selectionChanged();
                }
            } catch (e) {}
        }

            processWin(currentSectors[targetSectorIndex]);
        }
    }
    
    if (fastSpinEnabled) {
        const baseRepetition = 5;
        if (typeof currentTrackPosition !== 'undefined') {
            currentTrackPosition = (baseRepetition * numSectors + targetSectorIndex) * ITEM_WIDTH;
        }
        if (typeof isSpinning !== 'undefined') { isSpinning = false; }
        if (typeof updateTrack === 'function') { updateTrack(currentTrackPosition);
        const currentSectorIndexForHaptic = Math.floor((currentTrackPosition + ITEM_WIDTH / 2) / ITEM_WIDTH);
        if (typeof window.lastHapticSector === 'undefined') window.lastHapticSector = currentSectorIndexForHaptic;
        if (window.lastHapticSector !== currentSectorIndexForHaptic) {
            window.lastHapticSector = currentSectorIndexForHaptic;
            try {
                if (window.Telegram && window.Telegram.WebApp && window.Telegram.WebApp.HapticFeedback) {
                    window.Telegram.WebApp.HapticFeedback.selectionChanged();
                }
            } catch (e) {}
        }
 }
        
        if (typeof processWin === 'function') {
            processWin(currentSectors[targetSectorIndex]);
        } else {
            // fallback if it's the other context
            processWin(currentSectors[targetSectorIndex]);
        }
    } else {
        requestAnimationFrame(animateWheel);
    }

}

function processWin(sector) {
    const container = document.querySelector(".reactor-space.roulette-v2");
    if (container) triggerParticleExplosion(container);
    
    // Берём готовый текст сообщения от бэкенда (или подставляем запасной вариант)
    const winMessage = window.lastSpinResult?.message || ("Вам начислено " + sector.label + "!");
    
    if (sector.type === 'stars') {
        // Берём точный баланс с сервера (звёзды уже прибавлены на бэкенде)
        if (typeof window.lastSpinResult?.new_balance === 'number') {
            currentStars = window.lastSpinResult.new_balance;
        } else {
            currentStars += sector.value;
        }
        if (typeof updateStarsDisplay === 'function') updateStarsDisplay();

        // Задача 1: плашка с точным количеством выпавших звёзд из ответа API.
        // Например: "Вы выиграли +15 ⭐!"
        const amount = window.lastSpinResult?.amount;
        const exactStarsMsg = (typeof amount === 'number')
            ? `Вы выиграли +${Number.isInteger(amount) ? amount : amount.toFixed(2)} ⭐!`
            : winMessage;
        openModalWindow("Вы выиграли!", exactStarsMsg, "Забрать приз", "claim_prize", sector);
    } else if (sector.type === 'ticket') {
        if (typeof window.lastSpinResult?.new_balance === 'number') {
            currentStars = window.lastSpinResult.new_balance;
        } else {
            currentStars += 10;
        }
        if (typeof updateStarsDisplay === 'function') updateStarsDisplay();
        openModalWindow("Вы выиграли!", winMessage, "Забрать приз", "claim_prize", sector);
    } else if (sector.type === 'nft') {
        // Для NFT-подарка баланс уже списан сервером за прокрут
        if (typeof window.lastSpinResult?.new_balance === 'number') {
            currentStars = window.lastSpinResult.new_balance;
        }
        if (typeof updateStarsDisplay === 'function') updateStarsDisplay();

        // Инвентарь: используем данные NFT от сервера (точное имя, цена, картинка)
        const nftData = window.lastSpinResult?.nft;
        if (nftData) {
            addToInventory({
                type: 'nft',
                label: nftData.label,
                iconPath: nftData.icon_path,
                emoji: nftData.emoji || '🎁',
                value: nftData.stars_value || 1
            });
        } else if (typeof addToInventory === 'function') {
            addToInventory(sector);
        }

        // Карточка выпавшего NFT в модалке (изображение берётся из сектора колеса,
        // поэтому они совпадают благодаря наводке в startReactor)
        openModalWindow("ВЫ ВЫИГРАЛИ NFT!", winMessage, "Забрать приз", "claim_prize", sector);
    }
}

function toggleWheelMode() {
    const reactorPage = document.getElementById('page-reactor');
    const loader = document.getElementById('premium-loader');
    
    if (loader) loader.classList.remove('hidden');
    
    setTimeout(() => {
        currentMode = (currentMode === 'standard') ? 'premium' : 'standard';
        sectors = WHEEL_MODES[currentMode].sectors;

        if (reactorPage) {
            reactorPage.classList.toggle('premium-mode', currentMode === 'premium');
        }

        buildTrack(); 

        loadedImagesCount = 0;
        totalImagesToLoad = sectors.length;
        loadResources();
        
        if (loader) loader.classList.add('hidden');
    }, 1000);
}

// ==========================================
// НАВИГАЦИЯ И ИНТЕРФЕЙС
// ==========================================
function navigateTo(pageId) {
    document.querySelectorAll('.app-page').forEach(page => page.classList.remove('active'));
    const targetPage = document.getElementById(`page-${pageId}`);
    if (targetPage) targetPage.classList.add('active');
    
    document.querySelectorAll('.nav-item').forEach(item => item.classList.remove('active'));
    document.querySelectorAll('.nav-island-circle').forEach(circle => circle.classList.remove('active'));
    document.querySelectorAll('.nav-island-profile').forEach(prof => prof.classList.remove('active'));
    
    if (pageId === 'home') {
        const navHome = document.getElementById('nav-item-home');
        if (navHome) navHome.classList.add('active');
    } else if (pageId === 'profile') {
        const navProfile = document.getElementById('nav-item-profile');
        if (navProfile) navProfile.classList.add('active');
        updateProfileData();
    } else {
        const navItem = document.getElementById(`nav-item-${pageId}`);
        if (navItem) navItem.classList.add('active');
    }
    updateNavLens();
}

function switchScreen(containerId) {
    document.querySelectorAll('.app-page').forEach(page => {
        if (page.id === containerId) {
            page.classList.add('active');
        } else {
            page.classList.remove('active');
        }
    });

    const pageId = containerId.replace('page-', '');
    
    document.querySelectorAll('.nav-item').forEach(item => item.classList.remove('active'));
    document.querySelectorAll('.nav-island-circle').forEach(circle => circle.classList.remove('active'));
    document.querySelectorAll('.nav-island-profile').forEach(prof => prof.classList.remove('active'));
    
    if (pageId === 'home') {
        const navHome = document.getElementById('nav-item-home');
        if (navHome) navHome.classList.add('active');
    } else if (pageId === 'profile') {
        const navProfile = document.getElementById('nav-item-profile');
        if (navProfile) navProfile.classList.add('active');
        updateProfileData();
    } else {
        const navItem = document.getElementById(`nav-item-${pageId}`);
        if (navItem) navItem.classList.add('active');
    }
    updateNavLens();
}

function openScreen(screenId) {
    if (screenId === 'inventory') {
        openInventory();
    } else if (screenId === 'shop') {
        navigateTo('shop');
    } else if (screenId === 'roulette') {
        navigateTo('reactor');
    }
}

function updateNavLens() {
    const activeItem = document.querySelector('.nav-item.active');
    const lens = document.getElementById('nav-lens');
    const capsule = document.querySelector('.bottom-nav-capsule');
    
    if (lens && capsule) {
        if (activeItem) {
            lens.style.opacity = "1";
            lens.style.transform = "scale(1)";
            
            const capsuleRect = capsule.getBoundingClientRect();
            const itemRect = activeItem.getBoundingClientRect();
            const relativeLeft = itemRect.left - capsuleRect.left;
            
            const currentLeft = parseFloat(lens.style.left) || relativeLeft;
            const distance = Math.abs(relativeLeft - currentLeft);
            
            if (distance > 10) {
                lens.style.width = `${itemRect.width * 1.15}px`;
                setTimeout(() => {
                    lens.style.width = `${itemRect.width}px`;
                }, 200);
            } else {
                lens.style.width = `${itemRect.width}px`;
            }
            lens.style.left = `${relativeLeft}px`;
        } else {
            lens.style.opacity = "0";
            lens.style.transform = "scale(0.6)";
        }
    }
}

window.addEventListener('resize', updateNavLens);

// ==========================================
// ИНВЕНТАРЬ И МАГАЗИН
// ==========================================
function openInventory() {
    const modal = document.getElementById('inventory-modal');
    if (modal) modal.classList.add('open');
}

function closeInventory() {
    const modal = document.getElementById('inventory-modal');
    if (modal) modal.classList.remove('open');
}

function updateStarsDisplay() {
    localStorage.setItem('onyx_stars', currentStars);
    const starsValueElem = document.getElementById('stars-value');
    if (starsValueElem) {
        starsValueElem.innerText = currentStars.toLocaleString('ru-RU');
    }
    const profileStarsElem = document.getElementById('profile-stars');
    if (profileStarsElem) {
        profileStarsElem.innerText = currentStars.toLocaleString('ru-RU');
    }
}

function getExchangeValue(item) {
    const values = {
        'Candy Cane': 50,
        'Valentine Box': 100,
        'Snoop Dogg': 150,
        'Snoop Cigar': 150,
        'Tama Gadget': 120,
        'Snake Box': 80,
        'Evil Eye': 90,
        'Diamond Ring': 130,
        'Golden Onyx': 300,
        'Cyber Car': 250,
        'Legendary Box': 200
    };
    return values[item.label] || 50;
}

function addToInventory(item) {
    let inventory = [];
    try {
        const stored = localStorage.getItem('inventory');
        if (stored) {
            inventory = JSON.parse(stored);
        }
    } catch (e) {
        console.error("Error reading inventory from localStorage", e);
    }
    
    const newItem = {
        id: 'item_' + Date.now() + '_' + Math.floor(Math.random() * 1000),
        type: item.type,
        label: item.label,
        iconPath: item.iconPath,
        emoji: item.emoji || '🎁',
        value: item.value || 1
    };
    
    inventory.push(newItem);
    localStorage.setItem('inventory', JSON.stringify(inventory));
    
    renderInventory();
}

function renderInventory() {
    const grid = document.getElementById('inventory-grid');
    const emptyState = document.getElementById('inventory-empty');
    if (!grid) return;
    
    let inventory = [];
    try {
        const stored = localStorage.getItem('inventory');
        if (stored) {
            inventory = JSON.parse(stored);
        }
    } catch (e) {
        console.error("Error reading inventory from localStorage", e);
    }
    
    if (inventory.length === 0) {
        grid.style.display = 'none';
        if (emptyState) emptyState.style.display = 'block';
    } else {
        grid.style.display = 'flex';
        if (emptyState) emptyState.style.display = 'none';
        
        grid.innerHTML = inventory.map((item, index) => {
            // Получаем точный путь к PNG через нашу единую функцию
            const imageSrc = getImageUrl(item.iconPath);
            
            let assetHtml = '';
            if (!imageSrc) {
                console.error(`Missing or broken iconPath for item: ${item.label} (Index: ${index})`, item);
                assetHtml = `<div class="inventory-item-asset placeholder-item" style="background: rgba(255,255,255,0.05); border: 1px dashed rgba(255,255,255,0.2); border-radius: 12px;"></div>`;
            } else {
                assetHtml = `<img src="${imageSrc}" class="inventory-item-asset" alt="${item.label}" style="width: 100%; height: 100%; object-fit: contain;" onerror="console.error('Failed to load image asset: ' + this.src)">`;
            }
            
            return `
                <div class="inventory-item-card" style="justify-content: space-between;">
                    ${assetHtml}
                    <div class="inventory-actions">
                        <button class="btn-shop-buy" onclick="exchangeItem('${item.id}')" style="padding: 8px 16px; font-size: 11px; border-radius: 12px; width: 120px; white-space: nowrap; height: auto; background: #a855f7; border: none; font-weight: 700;">Обменять</button>
                        <button class="btn-shop-buy" onclick="withdrawItem('${item.id}')" style="padding: 8px 16px; font-size: 11px; border-radius: 12px; width: 120px; white-space: nowrap; background: rgba(255, 255, 255, 0.05); border: 1px solid rgba(255, 255, 255, 0.1); height: auto; color: rgba(255,255,255,0.6);">Вывести</button>
                    </div>
                </div>
            `;
        }).join('');
    }
}

// Синхронизация серверного инвентаря NFT с localStorage (объединение без дублей).
// Сервер — источник правды: предметы, выпавшие в WebApp на любом устройстве,
// подтягиваются и здесь.
async function loadInventoryFromServer() {
    const userId = getUserId();
    try {
        const data = await apiFetch('/api/inventory?user_id=' + userId, { method: 'GET' });
        if (!data || data.status !== 'success' || !Array.isArray(data.inventory)) return;

        let inventory = [];
        try {
            const stored = localStorage.getItem('inventory');
            if (stored) inventory = JSON.parse(stored);
        } catch (e) {
            inventory = [];
        }
        if (!Array.isArray(inventory)) inventory = [];

        const seen = new Set(inventory.map(it => (it.item_id || it.label) + '|' + it.label));

        data.inventory.forEach(serverItem => {
            const isNft = serverItem.icon_path && String(serverItem.icon_path).indexOf('_nft') !== -1;
            const key = (serverItem.item_id || serverItem.label) + '|' + serverItem.label;
            let exists = seen.has(key);
            // Старые локальные предметы без item_id — сверяем по label
            if (!exists) {
                exists = inventory.some(it => it.label === serverItem.label);
            }
            if (!exists) {
                inventory.push({
                    id: 'item_' + (serverItem.item_id || 'nft') + '_' +
                        Date.now() + '_' + Math.floor(Math.random() * 1000),
                    type: isNft ? 'nft' : (serverItem.type || 'nft'),
                    label: serverItem.label,
                    iconPath: serverItem.icon_path,
                    emoji: serverItem.emoji || '🎁',
                    value: (typeof serverItem.stars_value === 'number' && serverItem.stars_value > 0)
                        ? serverItem.stars_value
                        : 1
                });
                seen.add(key);
            }
        });

        localStorage.setItem('inventory', JSON.stringify(inventory));
        if (typeof renderInventory === 'function') renderInventory();
        console.log('Инвентарь синхронизирован с сервера:', data.inventory.length);
    } catch (e) {
        console.warn('Не удалось загрузить инвентарь с сервера:', e);
    }
}

function exchangeItem(id) {
    let inventory = [];
    try {
        const stored = localStorage.getItem('inventory');
        if (stored) {
            inventory = JSON.parse(stored);
        }
    } catch (e) {
        console.error("Error reading inventory from localStorage", e);
    }
    
    const itemIndex = inventory.findIndex(item => item.id === id);
    if (itemIndex > -1) {
        const item = inventory[itemIndex];
        const value = getExchangeValue(item);
        
        inventory.splice(itemIndex, 1);
        localStorage.setItem('inventory', JSON.stringify(inventory));
        
        currentStars += value;
        updateStarsDisplay();
        
        try {
            if (window.Telegram && window.Telegram.WebApp && window.Telegram.WebApp.HapticFeedback) {
                window.Telegram.WebApp.HapticFeedback.notificationOccurred('success');
            }
        } catch (e) {}
        
        renderInventory();
        
        openModalWindow("ОБМЕН ЗАВЕРШЕН", `Предмет ${item.label} успешно обменен на ${value} ⭐️!`, "ОТЛИЧНО", "close");
    }
}

function withdrawItem(id) {
    try {
        if (window.Telegram && window.Telegram.WebApp && window.Telegram.WebApp.HapticFeedback) {
            window.Telegram.WebApp.HapticFeedback.impactOccurred('medium');
        }
    } catch (e) {}
    
    alert("Заявка на вывод принята!");
}

function renderShop() {
    const shopContainer = document.getElementById('market-container');
    if (!shopContainer) return;
    
    let donateHtml = `
        <div id="donate-section" class="donate-card">
            <h3 class="donate-title">Пополнение баланса</h3>
            <div class="donate-buttons">
                <button class="btn-donate" onclick="initiatePayment(100)">
                    <span>100 Stars</span>
                    <img src="telegram_star.png?v=${ASSET_VERSION}" class="donate-star-icon" alt="Stars">
                </button>
                <button class="btn-donate" onclick="initiatePayment(500)">
                    <span>500 Stars</span>
                    <img src="telegram_star.png?v=${ASSET_VERSION}" class="donate-star-icon" alt="Stars">
                </button>
                <button class="btn-donate" onclick="initiatePayment(1000)">
                    <span>1000 Stars</span>
                    <img src="telegram_star.png?v=${ASSET_VERSION}" class="donate-star-icon" alt="Stars">
                </button>
            </div>
        </div>
    `;

    let productsHtml = shopProducts.map(product => `
        <div class="shop-item-card">
            <span class="shop-item-emoji">${product.fallbackEmoji}</span>
            <div class="shop-item-name">${product.name}</div>
            <div class="shop-item-desc">${product.description}</div>
            <button class="btn-shop-buy" onclick="purchaseWithStars('${product.id}')">
                <span>Купить за ${product.price}</span>
                <img src="telegram_star.png?v=${ASSET_VERSION}" class="shop-buy-star" alt="Stars">
            </button>
        </div>
    `).join('');

    shopContainer.innerHTML = donateHtml + productsHtml;
}

async function purchaseWithStars(itemId) {
    const product = shopProducts.find(p => p.id === itemId);
    if (!product) return;
    
    const tg = window.Telegram?.WebApp;
    const userId = tg?.initDataUnsafe?.user?.id || 123456789;

    try {
        // 1. Запрашиваем invoice_link у бэкенда
        let data;
        try {
            data = await apiFetch('/api/buy-stars', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ user_id: userId, amount: product.price })
            });
        } catch (e) {
            let msg = 'Сервер недоступен. Попробуйте позже.';
            if (e && e.status === 401) msg = 'Ошибка авторизации. Откройте игру заново из Telegram.';
            else if (e && e.message) msg = e.message;
            openModalWindow("ОШИБКА", msg, "ЗАКРЫТЬ", "close");
            return;
        }

        if (data.status !== 'success' || !data.invoice_link) {
            openModalWindow("ОШИБКА", data.message || "Не удалось создать счёт для оплаты.", "ЗАКРЫТЬ", "close");
            return;
        }

        // 2. Открываем нативный invoice-модал Telegram
        if (window.Telegram && window.Telegram.WebApp && window.Telegram.WebApp.openInvoice) {
            window.Telegram.WebApp.openInvoice(data.invoice_link, (status) => {
                if (status === 'paid') {
                    // Платёж прошёл — списываем локально (сервер зачислит через successful_payment)
                    currentStars -= product.price;
                    if (typeof updateStarsDisplay === 'function') updateStarsDisplay();
                    try {
                        if (window.Telegram && window.Telegram.WebApp && window.Telegram.WebApp.HapticFeedback) {
                            window.Telegram.WebApp.HapticFeedback.notificationOccurred('success');
                        }
                    } catch (hapticError) {}
                    openModalWindow("УСПЕШНО", `Куплен бустер: ${product.name}!\nАктивировано: ${product.description}.`, "ОТЛИЧНО", "close");
                } else {
                    openModalWindow("ОШИБКА", "Оплата отменена или не удалась.", "ЗАКРЫТЬ", "close");
                }
            });
        } else {
            // Демо-режим вне Telegram
            currentStars -= product.price;
            if (typeof updateStarsDisplay === 'function') updateStarsDisplay();
            openModalWindow("УСПЕШНО", `[DEMO] Куплен бустер: ${product.name}!`, "ОТЛИЧНО", "close");
        }
    } catch (e) {
        console.error("Ошибка при покупке Stars:", e);
        openModalWindow("ОШИБКА", "Сервер недоступен. Попробуйте позже.", "ЗАКРЫТЬ", "close");
    }
}

async function initiatePayment(amount) {
    console.log("Запрос на покупку: " + amount + " Stars");

    const tg = window.Telegram?.WebApp;
    const userId = tg?.initDataUnsafe?.user?.id || 123456789;

    try {
        // 1. Запрашиваем invoice_link у бэкенда
        let data;
        try {
            data = await apiFetch('/api/buy-stars', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ user_id: userId, amount: amount })
            });
        } catch (e) {
            let msg = 'Сервер недоступен. Попробуйте позже.';
            if (e && e.status === 401) msg = 'Ошибка авторизации. Откройте игру заново из Telegram.';
            else if (e && e.message) msg = e.message;
            openModalWindow("ОШИБКА", msg, "ЗАКРЫТЬ", "close");
            return;
        }

        if (data.status !== 'success' || !data.invoice_link) {
            openModalWindow("ОШИБКА", data.message || "Не удалось создать счёт для оплаты.", "ЗАКРЫТЬ", "close");
            return;
        }

        // 2. Открываем нативный invoice-модал Telegram
        if (window.Telegram && window.Telegram.WebApp && window.Telegram.WebApp.openInvoice) {
            window.Telegram.WebApp.openInvoice(data.invoice_link, (status) => {
                if (status === 'paid') {
                    // Оптимистично показываем начисление...
                    currentStars += amount;
                    if (typeof updateStarsDisplay === 'function') {
                        updateStarsDisplay();
                    } else {
                        const starsValElem = document.getElementById('stars-value');
                        if (starsValElem) {
                            starsValElem.innerText = currentStars.toLocaleString('ru-RU');
                        }
                    }
                    openModalWindow("УСПЕШНО", `Оплата прошла успешно! +${amount} Stars начислены.`, "ОТЛИЧНО", "close");
                    // ...и сразу сверяем баланс с БД: successful_payment на бэкенде
                    // уже начислил stars_amount на user.balance — подтягиваем правду от сервера
                    loadUserBalance(4);
                } else {
                    openModalWindow("ОШИБКА", "Оплата отменена или не удалась.", "ЗАКРЫТЬ", "close");
                }
            });
        } else {
            // Демо-режим вне Telegram: invoice_link просто логируем
            console.log("Invoice link (demo):", data.invoice_link);
            currentStars += amount;
            if (typeof updateStarsDisplay === 'function') {
                updateStarsDisplay();
            } else {
                const starsValElem = document.getElementById('stars-value');
                if (starsValElem) {
                    starsValElem.innerText = currentStars.toLocaleString('ru-RU');
                }
            }
            openModalWindow("УСПЕШНО", `[DEMO] Оплата прошла успешно! +${amount} Stars начислены.`, "ОТЛИЧНО", "close");
        }
    } catch (e) {
        console.error("Ошибка при создании инвойса Stars:", e);
        openModalWindow("ОШИБКА", "Сервер недоступен. Попробуйте позже.", "ЗАКРЫТЬ", "close");
    }
}

// ==========================================
// 👤 ЛОГИКА ПРОФИЛЯ TELEGRAM (#profile-container)
// ==========================================
function updateProfileData() {
    let name = "Anonymous Collector";
    let username = "@onyx_collector";
    let userId = "ID: 12345678";
    let avatarUrl = "onyx_mascot.png?v=" + ASSET_VERSION;

    try {
        if (window.Telegram && window.Telegram.WebApp && window.Telegram.WebApp.initDataUnsafe && window.Telegram.WebApp.initDataUnsafe.user) {
            const user = window.Telegram.WebApp.initDataUnsafe.user;
            if (user.first_name) {
                name = user.first_name;
                if (user.last_name) {
                    name += " " + user.last_name;
                }
            }
            if (user.username) {
                username = "@" + user.username;
            } else {
                username = "";
            }
            if (user.id) {
                userId = "ID: " + user.id;
            }
            if (user.photo_url) {
                avatarUrl = user.photo_url;
            } else {
                avatarUrl = "onyx_mascot.png?v=" + ASSET_VERSION;
            }
        }
    } catch (e) {
        console.warn("Ошибка получения данных Telegram WebApp:", e);
    }

    // Заполнение элементов на странице профиля
    const nameElem = document.getElementById('user-name');
    const usernameElem = document.getElementById('user-handle');
    const idElem = document.getElementById('user-id');
    const avatarElem = document.getElementById('user-avatar');
    const starsElem = document.getElementById('profile-stars');
    const refCountElem = document.getElementById('profile-ref-count');
    const regDateElem = document.getElementById('profile-reg-date');

    if (nameElem) nameElem.innerText = name;
    if (usernameElem) {
        if (username) {
            usernameElem.innerText = username;
            usernameElem.style.display = "block";
        } else {
            usernameElem.style.display = "none";
        }
    }
    if (idElem) idElem.innerText = userId;
    if (avatarElem) {
        avatarElem.src = avatarUrl;
    }
    if (starsElem) {
        starsElem.innerText = currentStars.toLocaleString('ru-RU');
    }
    if (refCountElem) {
        const count = localStorage.getItem('onyx_referral_count') || '0';
        refCountElem.innerText = count;
    }
    if (regDateElem) {
        let regDate = localStorage.getItem('onyx_reg_date');
        if (!regDate) {
            const d = new Date();
            d.setDate(d.getDate() - 3); // Имитация регистрации 3 дня назад
            const day = String(d.getDate()).padStart(2, '0');
            const month = String(d.getMonth() + 1).padStart(2, '0');
            const year = d.getFullYear();
            regDate = `${day}.${month}.${year}`;
            localStorage.setItem('onyx_reg_date', regDate);
        }
        regDateElem.innerText = regDate;
    }
    
    // Также обновим аватарку в нижней панели, если она там есть
    document.querySelectorAll('.user-tg-avatar').forEach(img => {
        img.src = avatarUrl;
    });
}

function openSettings() {
    try {
        if (window.Telegram && window.Telegram.WebApp && window.Telegram.WebApp.HapticFeedback) {
            window.Telegram.WebApp.HapticFeedback.impactOccurred('light');
        }
    } catch (e) {}
    
    const fastSpin = localStorage.getItem('onyx_fast_spin') === 'true';
    
    const descHTML = `
        <div style="text-align: left; margin-top: 15px;">
            <label style="display: flex; align-items: center; justify-content: space-between; padding: 10px; background: rgba(255,255,255,0.05); border-radius: 12px; border: 1px solid rgba(255,255,255,0.1);">
                <span style="font-size: 14px; font-weight: 600;">Быстрая рулетка (Без анимации)</span>
                <input type="checkbox" id="fast-spin-toggle" style="width: 20px; height: 20px; accent-color: #c084fc;" ${fastSpin ? 'checked' : ''} onchange="toggleFastSpin(this.checked)">
            </label>
        </div>
    `;
    
    openModalWindow("НАСТРОЙКИ", descHTML, "ЗАКРЫТЬ", "close");
}

window.toggleFastSpin = function(checked) {
    localStorage.setItem('onyx_fast_spin', checked ? 'true' : 'false');
    fastSpinEnabled = checked;
};

function openSupport() {
    try {
        if (window.Telegram && window.Telegram.WebApp && window.Telegram.WebApp.HapticFeedback) {
            window.Telegram.WebApp.HapticFeedback.impactOccurred('light');
        }
    } catch (e) {}
    openModalWindow("ПОДДЕРЖКА", "По всем вопросам и предложениям пишите в нашу официальную службу поддержки:\n\n@onyx_reactor_support", "ПОНЯТНО", "close");
}

// Экспортируем в глобальный объект window
window.updateProfileData = updateProfileData;
window.openSettings = openSettings;
window.openSupport = openSupport;
window.addToInventory = addToInventory;
window.renderInventory = renderInventory;
window.exchangeItem = exchangeItem;
window.withdrawItem = withdrawItem;
window.updateStarsDisplay = updateStarsDisplay;
window.switchScreen = switchScreen;
window.openScreen = openScreen;

// Запуск приложения
initReactor();
updateProfileData();
updateStarsDisplay();
loadUserBalance(); // Запрашиваем /api/user и выставляем реальный баланс из БД
renderInventory();
loadInventoryFromServer(); // Запрашиваем /api/inventory и мержим серверный инвентарь NFT
// ==========================================
// ЛОГИКА ЗАДАНИЯ "ПРИГЛАСИ ДРУГА" (tasks.js)
// ==========================================

// Инициализация при загрузке скрипта
if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initReferrals);
    document.addEventListener("DOMContentLoaded", function () {
        if (typeof loadUserProfileAndFeatures === "function") {
            loadUserProfileAndFeatures().catch(function (e) { console.error("[Init] loadUserProfileAndFeatures failed:", e); });
        }
    });
} else {
    initReferrals();
    if (typeof loadUserProfileAndFeatures === "function") {
        loadUserProfileAndFeatures().catch(function (e) { console.error("[Init] loadUserProfileAndFeatures failed:", e); });
    }
}

function initReferrals() {
    // Проверяем наличие реферального параметра в URL
    const urlParams = new URLSearchParams(window.location.search);
    let hasRef = urlParams.has('ref') || urlParams.has('tgWebAppStartParam') || urlParams.has('startapp');
    
    // Проверяем Telegram WebApp start parameter
    try {
        if (window.Telegram && window.Telegram.WebApp && window.Telegram.WebApp.initDataUnsafe && window.Telegram.WebApp.initDataUnsafe.start_param) {
            hasRef = true;
        }
    } catch (e) {
        console.warn("Telegram WebApp API не доступен или ошибка парсинга:", e);
    }
    
    if (hasRef) {
        // Чтобы избежать ложных срабатываний при обновлении страницы, используем sessionStorage
        if (!sessionStorage.getItem('onyx_ref_counted')) {
            sessionStorage.setItem('onyx_ref_counted', 'true');
            let currentCount = parseInt(localStorage.getItem('onyx_referral_count') || '0');
            currentCount += 1;
            localStorage.setItem('onyx_referral_count', currentCount.toString());
            
            // Аккуратно очищаем строку параметров URL для красивого UX
            if (window.history && window.history.replaceState) {
                const cleanUrl = window.location.protocol + "//" + window.location.host + window.location.pathname;
                window.history.replaceState({ path: cleanUrl }, '', cleanUrl);
            }
            
            // Показываем красивое модальное окно с приветствием
            setTimeout(() => {
                if (typeof openModalWindow === 'function') {
                    openModalWindow("УСПЕШНЫЙ ПЕРЕХОД", "Вы перешли по реферальной ссылке! Владельцу начислено +1 приглашение.", "ОТЛИЧНО", "close");
                }
            }, 1200);
        }
    }
    
    updateReferralUI();
}

// Функция обновления интерфейса карточки реферального задания
function updateReferralUI() {
    const titleElem = document.getElementById('task-ref-title');
    const buttonElem = document.getElementById('btn-ref-action');
    const rewardElem = document.getElementById('task-ref-reward');
    
    if (!titleElem || !buttonElem) return;
    
    const count = parseInt(localStorage.getItem('onyx_referral_count') || '0');
    
    if (count >= 2) {
        // Изменение статуса на "Доступен бесплатный прокрут", кнопка -> "Крутить!"
        titleElem.innerText = "Доступен бесплатный прокрут";
        rewardElem.innerText = "РЕФЕРАЛЬНЫЙ БОНУС";
        buttonElem.innerText = "Крутить!";
        buttonElem.style.background = "rgba(0, 255, 166, 0.2)";
        buttonElem.style.color = "#00ffa6";
        buttonElem.style.borderColor = "#00ffa6";
    } else {
        // Стандартный режим накопления рефералов
        titleElem.innerText = `Пригласи друга (${count}/2)`;
        rewardElem.innerText = "Бесплатный прокрут";
        buttonElem.innerText = "Пригласить";
        // Восстанавливаем оригинальный стиль "Liquid Glass"
        buttonElem.style.background = "rgba(255, 255, 255, 0.1)";
        buttonElem.style.color = "#ffffff";
        buttonElem.style.borderColor = "rgba(255, 255, 255, 0.2)";
    }
}

// Основной обработчик кнопки реферального задания
function handleReferralAction() {
    const count = parseInt(localStorage.getItem('onyx_referral_count') || '0');
    
    if (count >= 2) {
        // Запуск бесплатной рулетки
        spinRoulette('daily');
        
        // Сброс счетчика для следующего цикла
        localStorage.setItem('onyx_referral_count', '0');
        sessionStorage.removeItem('onyx_ref_counted');
        
        // Обновление UI
        updateReferralUI();
    } else {
        // Генерация реферальной ссылки
        const refLink = window.location.origin + window.location.pathname + "?ref=1";
        
        // Копирование в буфер обмена
        copyToClipboard(refLink);
        
        // Показываем диалоговое окно с деталями и возможностью скопировать/протестировать
        if (typeof openModalWindow === 'function') {
            openModalWindow(
                "ПРИГЛАСИТЬ", 
                `Ссылка скопирована!\n\nОтправьте её другу. Для теста откройте её в новой вкладке — каждый переход прибавит +1.\n\nСсылка: ${refLink}`, 
                "ОТЛИЧНО", 
                "close"
            );
        }
        
        console.log("Реферальная ссылка скопирована:", refLink);
    }
}


// ============================================================
// DAILY STREAKS + REFERRAL ENGINE (added integration)
// ============================================================
// ============================================================
// DAILY STREAKS — UI logic
// ============================================================
function showStreakBadge(days) {
    const badge = document.getElementById('streak-badge');
    const countEl = document.getElementById('streak-count');
    if (!badge) return;
    if (days > 0) {
        badge.style.display = 'inline-flex';
        if (countEl) countEl.textContent = days;
    } else {
        badge.style.display = 'none';
    }
}

function showToast(message, durationMs) {
    durationMs = durationMs || 2500;
    const existing = document.getElementById('toast-notification');
    if (existing) existing.remove();

    const toast = document.createElement('div');
    toast.id = 'toast-notification';
    toast.textContent = message;
    Object.assign(toast.style, {
        position: 'fixed',
        bottom: '80px',
        left: '50%',
        transform: 'translateX(-50%)',
        background: 'rgba(0,0,0,0.85)',
        color: '#fff',
        padding: '10px 18px',
        borderRadius: '12px',
        fontSize: '14px',
        zIndex: '9999',
        textAlign: 'center',
        maxWidth: '90%',
        backdropFilter: 'blur(8px)',
        WebkitBackdropFilter: 'blur(8px)',
        boxShadow: '0 8px 24px rgba(0,0,0,0.4)',
    });
    document.body.appendChild(toast);

    setTimeout(function() {
        toast.style.opacity = '0';
        toast.style.transition = 'opacity 0.3s';
        setTimeout(function() { toast.remove(); }, 300);
    }, durationMs);
}

function setupStreakBadgeTap() {
    const badge = document.getElementById('streak-badge');
    if (!badge) return;
    badge.addEventListener('click', function() {
        const msg = currentStreakDays > 0
            ? '🔥 Ваш streak: ' + currentStreakDays + ' дней подряд! Продолжайте играть ежедневно, чтобы удерживать streak.'
            : '🔥 Начните играть сегодня — и ваш streak начнёт расти!';
        showToast(msg, 3000);
    });
}

// ============================================================
// REFERRAL ENGINE — data loading & milestones
// ============================================================
function showReferralBlock() {
    const block = document.getElementById('referral-block');
    if (block) block.style.display = 'block';
}

async function loadReferralData() {
    try {
        // 1. Fetch user profile (includes invite_count + claimed milestones)
        const profileRes = await apiFetch('/api/user/me');
        if (!profileRes.ok) throw new Error('Failed to load profile');
        const profileData = await profileRes.json();

        if (profileData && profileData.user) {
            const u = profileData.user;
            currentInviteCount = u.invite_count || 0;
            currentReferralMilestonesClaimed = u.referral_milestones_claimed || [];

            const countEl = document.getElementById('referral-count');
            if (countEl) countEl.textContent = currentInviteCount;

            // Update legacy task card title too
            const taskTitle = document.getElementById('task-ref-title');
            if (taskTitle) taskTitle.innerText = 'Пригласи друга (' + currentInviteCount + ')';

            // 2. Fetch invite link
            const linkRes = await apiFetch('/api/referral/link');
            if (linkRes.ok) {
                const linkData = await linkRes.json();
                currentReferralInviteLink = linkData.invite_link || '';
                const linkInput = document.getElementById('referral-link-input');
                if (linkInput) linkInput.value = currentReferralInviteLink;
            }

            renderMilestones();
            showReferralBlock();
        }
    } catch (err) {
        console.error('[Referral] loadReferralData error:', err);
    }
}

function renderMilestones() {
    const listEl = document.getElementById('milestones-list');
    if (!listEl) return;
    listEl.innerHTML = '';

    for (let i = 0; i < REFERRAL_MILESTONES.length; i++) {
        const milestone = REFERRAL_MILESTONES[i];
        const isClaimed = currentReferralMilestonesClaimed.indexOf(milestone.id) !== -1;
        const isUnlocked = currentInviteCount >= milestone.requiredInvites;
        const isLocked = !isUnlocked && !isClaimed;

        const item = document.createElement('div');
        item.className = 'milestone-item' +
            (isClaimed ? ' claimed' : '') +
            (isLocked ? ' locked' : '');

        let info = '<div class="milestone-info">' +
            '<span class="milestone-icon">' + milestone.icon + '</span>' +
            '<span class="milestone-label">' + milestone.label + '</span>';
        if (isClaimed) {
            info += '<span class="milestone-badge">получено</span>';
        } else if (isUnlocked) {
            info += '<span class="milestone-reward">+' + milestone.starsReward + ' ⭐</span>';
        }
        info += '</div>';

        const btnText = isClaimed ? '✓ Получено' : (isLocked ? '🔒' : 'Забрать');
        const btnDisabled = (isClaimed || isLocked) ? 'disabled' : '';

        item.innerHTML = info +
            '<button class="btn-claim-milestone" data-milestone-id="' + milestone.id + '" ' + btnDisabled + '>' + btnText + '</button>';

        listEl.appendChild(item);
    }

    // Attach claim handlers
    const buttons = listEl.querySelectorAll('.btn-claim-milestone:not([disabled])');
    for (let b = 0; b < buttons.length; b++) {
        (function(btn) {
            btn.addEventListener('click', function() {
                const milestoneId = parseInt(btn.getAttribute('data-milestone-id'), 10);
                claimMilestone(milestoneId, btn);
            });
        })(buttons[b]);
    }
}

async function claimMilestone(milestoneId, buttonEl) {
    if (!buttonEl) return;
    buttonEl.disabled = true;
    buttonEl.textContent = '⏳';

    try {
        const res = await apiFetch('/api/referral/claim/' + milestoneId, { method: 'POST' });
        const data = await res.json();

        if (data && data.status === 'success' && data.success) {
            if (currentReferralMilestonesClaimed.indexOf(milestoneId) === -1) {
                currentReferralMilestonesClaimed.push(milestoneId);
            }
            renderMilestones();
            showToast('🎉 Вы получили ' + (data.stars_earned || 0) + '⭐ за этот мильстоун!');
        } else {
            showToast('❌ Не удалось забрать бонус. Попробуйте позже.');
            if (buttonEl) { buttonEl.disabled = false; buttonEl.textContent = 'Забрать'; }
        }
    } catch (err) {
        console.error('[Referral] claim error:', err);
        showToast('❌ Ошибка сети. Проверьте соединение.');
        if (buttonEl) { buttonEl.disabled = false; buttonEl.textContent = 'Забрать'; }
    }
}

// ============================================================
// REFERRAL ENGINE — invite link actions (copy / share)
// ============================================================
async function copyReferralLink() {
    const input = document.getElementById('referral-link-input');
    let link = currentReferralInviteLink || (input && input.value) || '';
    if (!link) {
        showToast('Ссылка пока недоступна');
        return;
    }

    try {
        if (navigator.clipboard && window.isSecureContext) {
            await navigator.clipboard.writeText(link);
            showToast('✅ Ссылка скопирована в буфер обмена');
        } else {
            if (input) { input.select(); }
            if (document.execCommand) { document.execCommand('copy'); }
            showToast('✅ Ссылка скопирована');
        }
    } catch (err) {
        showToast('❌ Не удалось скопировать');
    }
}

function selectReferralLink() {
    const input = document.getElementById('referral-link-input');
    if (input) input.select();
}

async function shareReferralLink() {
    const input = document.getElementById('referral-link-input');
    let link = currentReferralInviteLink || (input && input.value) || '';
    if (!link) {
        showToast('Ссылка пока недоступна');
        return;
    }

    // Try Telegram native share first
    if (window.Telegram && window.Telegram.WebApp && window.Telegram.WebApp.openLink) {
        try {
            window.Telegram.WebApp.openLink(link);
            return;
        } catch (e) { /* fall through */ }
    }

    // Fallback: Web Share API
    if (navigator.share) {
        try {
            await navigator.share({
                title: 'Пригласи друга в Onyx',
                text: 'Давай поиграем вместе!',
                url: link,
            });
        } catch (e) {
            showToast('Ссылка: ' + link);
        }
    } else {
        showToast('Ссылка: ' + link);
    }
}

// ============================================================
// INIT — load profiles, streaks & referral engine on startup
// ============================================================
async function loadUserProfileAndFeatures() {
    try {
        const res = await apiFetch('/api/user/me');
        if (!res.ok) throw new Error('Failed to load user');
        const data = await res.json();

        const user = data && data.user;
        if (!user) return;

        // ---- Streaks ----
        currentStreakDays = user.streak_days || 0;
        showStreakBadge(currentStreakDays);
        setupStreakBadgeTap();

        // ---- Referrals ----
        currentInviteCount = user.invite_count || 0;
        currentReferralMilestonesClaimed = user.referral_milestones_claimed || [];
        currentReferralInviteLink = '';

        await loadReferralData();
    } catch (err) {
        console.error('[Init] loadUserProfileAndFeatures error:', err);
    }
}

// Expose to window for inline onclick handlers
window.showStreakBadge = showStreakBadge;
window.loadUserProfileAndFeatures = loadUserProfileAndFeatures;
window.copyReferralLink = copyReferralLink;
window.selectReferralLink = selectReferralLink;
window.shareReferralLink = shareReferralLink;
window.claimMilestone = claimMilestone;
// Функция копирования в буфер обмена с поддержкой iframe-песочницы
function copyToClipboard(text) {
    if (navigator.clipboard && window.isSecureContext) {
        navigator.clipboard.writeText(text).then(() => {
            console.log("Скопировано успешно через navigator.clipboard");
        }).catch(err => {
            console.warn("navigator.clipboard не сработал, пробуем fallback:", err);
            fallbackCopy(text);
        });
    } else {
        fallbackCopy(text);
    }
}

function fallbackCopy(text) {
    const textArea = document.createElement("textarea");
    textArea.value = text;
    textArea.style.position = "fixed";
    textArea.style.left = "-999999px";
    textArea.style.top = "-999999px";
    document.body.appendChild(textArea);
    textArea.focus();
    textArea.select();
    try {
        document.execCommand('copy');
        console.log("Скопировано успешно через fallback (execCommand)");
    } catch (err) {
        console.error('Не удалось скопировать текст:', err);
    }
    document.body.removeChild(textArea);
}

// ==========================================
// ФУНКЦИЯ БЕСПЛАТНОГО ПРОКРУТА РУЛЕТКИ
// ==========================================
function spinRoulette(mode) {
    // Проверка глобального флага вращения из script.js
    if (typeof isSpinning !== 'undefined' && isSpinning) return;
    
    // Переход на страницу рулетки, чтобы пользователь видел процесс
    if (typeof navigateTo === 'function') {
        navigateTo('reactor');
    }
    
    // Тактильный фидбек для Telegram
    try {
        if (window.Telegram && window.Telegram.WebApp && window.Telegram.WebApp.HapticFeedback) {
            window.Telegram.WebApp.HapticFeedback.impactOccurred('medium');
        }
    } catch (e) {
        console.warn("Haptic Feedback недоступен:", e);
    }
    
    // Устанавливаем статус вращения
    if (typeof isSpinning !== 'undefined') {
        isSpinning = true;
    trackItems.forEach(item => {
        const inner = item.querySelector('.roulette-item-inner');
        if (inner) inner.style.transform = 'translate3d(0, 0px, 0)';
    });
    }
    
    const currentSectors = WHEEL_MODES[currentMode].sectors;
    const numSectors = currentSectors.length;
    
    const targetSectorIndex = Math.floor(Math.random() * numSectors); 
    const spinRepetitions = 15;
    const startPositionX = currentTrackPosition;
    
    const currentIndex = Math.round(startPositionX / ITEM_WIDTH);
    const targetIndex = currentIndex + (spinRepetitions * numSectors) + targetSectorIndex - (currentIndex % numSectors);
    
    const targetPositionX = targetIndex * ITEM_WIDTH;
    const distanceToTravel = targetPositionX - startPositionX;

    const startTime = performance.now();
    const duration = 5200;

    function customRouletteEase(t) {
        if (t < 0.5) {
            return 4 * t * t * t;
        } else {
            let p = (t - 0.5) * 2;
            const c4 = (2 * Math.PI) / 3;
            let elastic = p === 0 ? 0 : p === 1 ? 1 : Math.pow(2, -10 * p) * Math.sin((p * 10 - 0.75) * c4) + 1;
            return 0.5 + 0.5 * elastic;
        }
    }

    function animateWheel(now) {
        const elapsed = now - startTime;
        const progress = Math.min(elapsed / duration, 1);
        
        const easedProgress = customRouletteEase(progress);
        
        if (typeof currentTrackPosition !== 'undefined') {
            currentTrackPosition = startPositionX + distanceToTravel * easedProgress;
        }

        if (typeof updateTrack === 'function') {
            updateTrack(currentTrackPosition);
        const currentSectorIndexForHaptic = Math.floor((currentTrackPosition + ITEM_WIDTH / 2) / ITEM_WIDTH);
        if (typeof window.lastHapticSector === 'undefined') window.lastHapticSector = currentSectorIndexForHaptic;
        if (window.lastHapticSector !== currentSectorIndexForHaptic) {
            window.lastHapticSector = currentSectorIndexForHaptic;
            try {
                if (window.Telegram && window.Telegram.WebApp && window.Telegram.WebApp.HapticFeedback) {
                    window.Telegram.WebApp.HapticFeedback.selectionChanged();
                }
            } catch (e) {}
        }

        }

        if (progress < 1) {
            requestAnimationFrame(animateWheel);
        } else {
            const baseRepetition = 5;
            if (typeof currentTrackPosition !== 'undefined') {
                currentTrackPosition = (baseRepetition * numSectors + targetSectorIndex) * ITEM_WIDTH;
            }
            if (typeof isSpinning !== 'undefined') { isSpinning = false; }
            if (typeof updateTrack === 'function') { updateTrack(currentTrackPosition);
        const currentSectorIndexForHaptic = Math.floor((currentTrackPosition + ITEM_WIDTH / 2) / ITEM_WIDTH);
        if (typeof window.lastHapticSector === 'undefined') window.lastHapticSector = currentSectorIndexForHaptic;
        if (window.lastHapticSector !== currentSectorIndexForHaptic) {
            window.lastHapticSector = currentSectorIndexForHaptic;
            try {
                if (window.Telegram && window.Telegram.WebApp && window.Telegram.WebApp.HapticFeedback) {
                    window.Telegram.WebApp.HapticFeedback.selectionChanged();
                }
            } catch (e) {}
        }
 }
            
            if (typeof processWin === 'function') {
                processWin(currentSectors[targetSectorIndex]);
            }
        }
    }
    
    if (fastSpinEnabled) {
        const baseRepetition = 5;
        if (typeof currentTrackPosition !== 'undefined') {
            currentTrackPosition = (baseRepetition * numSectors + targetSectorIndex) * ITEM_WIDTH;
        }
        if (typeof isSpinning !== 'undefined') { isSpinning = false; }
        if (typeof updateTrack === 'function') { updateTrack(currentTrackPosition);
        const currentSectorIndexForHaptic = Math.floor((currentTrackPosition + ITEM_WIDTH / 2) / ITEM_WIDTH);
        if (typeof window.lastHapticSector === 'undefined') window.lastHapticSector = currentSectorIndexForHaptic;
        if (window.lastHapticSector !== currentSectorIndexForHaptic) {
            window.lastHapticSector = currentSectorIndexForHaptic;
            try {
                if (window.Telegram && window.Telegram.WebApp && window.Telegram.WebApp.HapticFeedback) {
                    window.Telegram.WebApp.HapticFeedback.selectionChanged();
                }
            } catch (e) {}
        }
 }
        
        if (typeof processWin === 'function') {
            processWin(currentSectors[targetSectorIndex]);
        } else {
            // fallback if it's the other context
            processWin(currentSectors[targetSectorIndex]);
        }
    } else {
        requestAnimationFrame(animateWheel);
    }

}

// Экспортируем функции в глобальную область видимости window
window.spinRoulette = spinRoulette;
window.handleReferralAction = handleReferralAction;
window.updateReferralUI = updateReferralUI;

window.closeInventory = closeInventory;
window.closeModalWindow = closeModalWindow;
window.handleModalAction = handleModalAction;
window.handleReferralAction = handleReferralAction;
window.navigateTo = navigateTo;
window.openInventory = openInventory;
window.openScreen = openScreen;
window.openSettings = openSettings;
window.openSupport = openSupport;
window.performSubscribeTask = performSubscribeTask;
window.startReactor = startReactor;
window.spinRoulette = typeof spinRoulette !== 'undefined' ? spinRoulette : undefined;
window.exchangeItem = typeof exchangeItem !== 'undefined' ? exchangeItem : undefined;
window.withdrawItem = typeof withdrawItem !== 'undefined' ? withdrawItem : undefined;
window.initiatePayment = typeof initiatePayment !== 'undefined' ? initiatePayment : undefined;
window.purchaseWithStars = typeof purchaseWithStars !== 'undefined' ? purchaseWithStars : undefined;
function triggerParticleExplosion(container) {
    const explosion = document.createElement('div');
    explosion.className = 'particle-explosion';
    
    const particleCount = 40;
    for (let i = 0; i < particleCount; i++) {
        const particle = document.createElement('div');
        particle.className = 'particle';
        
        const angle = Math.random() * Math.PI * 2;
        const distance = 80 + Math.random() * 120;
        
        const tx = Math.cos(angle) * distance + 'px';
        const ty = Math.sin(angle) * distance + 'px';
        
        particle.style.setProperty('--tx', tx);
        particle.style.setProperty('--ty', ty);
        
        const size = 3 + Math.random() * 6;
        particle.style.width = size + 'px';
        particle.style.height = size + 'px';
        
        // Add random colors via CSS vars
        const hue = Math.random() > 0.5 ? 280 : 330; // Purple to Pink
        particle.style.background = `radial-gradient(circle, #fff, hsl(${hue}, 100%, 75%), transparent)`;
        particle.style.boxShadow = `0 0 10px hsl(${hue}, 100%, 75%), 0 0 20px hsl(${hue}, 100%, 50%)`;
        
        // Random duration and delay
        particle.style.animationDuration = (0.6 + Math.random() * 0.4) + 's';
        particle.style.animationDelay = (Math.random() * 0.1) + 's';
        
        explosion.appendChild(particle);
    }
    
    container.appendChild(explosion);
    
    setTimeout(() => {
        explosion.remove();
    }, 1500);
}


// ==========================================
// DAILY REWARD LOGIC
// ==========================================
function checkDailyReward() {
    const lastClaim = localStorage.getItem('onyx_last_daily_claim');
    const now = new Date().getTime();
    
    // 24 hours in milliseconds
    const dayInMs = 24 * 60 * 60 * 1000;
    
    if (!lastClaim || (now - parseInt(lastClaim)) >= dayInMs) {
        openModalWindow(
            "ЕЖЕДНЕВНЫЙ БОНУС", 
            "Вам доступен ежедневный подарок: 50 ⭐️!", 
            "Забрать", 
            "claim_daily_reward"
        );
    }
}

// Add handling in handleModalAction
