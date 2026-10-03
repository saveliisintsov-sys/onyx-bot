// Хардкод удален: стартуем строго с 0, реальный баланс подтягивается с сервера (/api/user)
let currentStars = parseInt(localStorage.getItem('onyx_stars')) || 0;
let isSpinning = false;
let fastSpinEnabled = localStorage.getItem('onyx_fast_spin') === 'true';
let animationFrameId;
let isSubscribed = false;
let freeSpinAvailable = localStorage.getItem('onyx_free_spin_available') !== 'false';
let nextFreeSpinTime = parseInt(localStorage.getItem('onyx_next_free_spin')) || 0;

// --- Ежедневная серия (streaks): состояние, синхронизируемое с сервером ---
// Объявлено среди прочих глобальных переменных, т.к. обращение к состоянию
// (loadStreakState/applyStreakState) происходит уже при запуске приложения.
// Награды дублируют game_logic.STREAK_REWARDS и перезаписываются ответом
// сервера (поле streak_rewards в /api/user/me).
const DEFAULT_STREAK_REWARDS = [10, 20, 30, 40, 50, 60, 100];

let streakDays = 0;
let canClaimStreak = false;
let streakRewards = DEFAULT_STREAK_REWARDS.slice();
let streakStateLoaded = false;
let streakAutoShown = false;
let isClaimingStreak = false;

// Кэш-бюст для статики: iOS Telegram WebView агрессивно кэширует PNG и может
// возвращать устаревшие/404-картинки. Меняйте это значение при обновлении
// ассетов, чтобы все <img> принудительно перезапрашивались с новым URL.
const ASSET_VERSION = '1.0.5';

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

// ==========================================
// ТАКТИЛЬНЫЙ ОТКЛИК (Telegram Haptic Feedback)
// ==========================================
// Единая точка входа для вибрации в Mini App:
//   'light'   — нижнее меню (Bottom Nav), открытие экранов/модалок;
//   'medium'  — основные действия: Крутить / Продать / Подарить / Купить;
//   'heavy'   — редкие «жёсткие» события;
//   'success' — выигрыш в рулетке, успешная продажа / подарок / покупка.
// Безопасна вне Telegram и на клиентах без HapticFeedback (тихо игнорируем),
// поэтому вызывать её можно из любого обработчика без проверок на месте.
function triggerHaptic(type = 'light') {
    try {
        const haptic = window.Telegram?.WebApp?.HapticFeedback;
        if (!haptic) return;
        if (type === 'medium') {
            haptic.impactOccurred('medium');
        } else if (type === 'heavy') {
            haptic.impactOccurred('heavy');
        } else if (type === 'success') {
            haptic.notificationOccurred('success');
        } else {
            haptic.impactOccurred('light');
        }
    } catch (e) {
        /* HapticFeedback недоступен — не мешаем основному сценарию */
    }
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
                currentStars = normalizeStars(data.user.balance);
                localStorage.setItem('onyx_stars', String(currentStars));
                if (typeof updateStarsDisplay === 'function') {
                    updateStarsDisplay();
                }
                console.log('Баланс синхронизирован с сервера:', currentStars);
                // /api/user тоже отдаёт поля серии — держим бейдж в актуальном виде.
                if (typeof applyStreakState === 'function') {
                    applyStreakState(data.user);
                }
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
    if (modalActionType === "sell_item_confirm") {
        // Подтверждение продажи предмета из Инвентаря: закрываем окно
        // подтверждения и отправляем POST /api/inventory/sell (сервер
        // атомарно помечает предмет 'sold' и начисляет sell_price).
        closeModalWindow();
        executeSellItem();
    } else if (modalActionType === "claim_daily_reward") {
        // +50 ⭐ начисляет СЕРВЕР в bonus_stars (разово) — клиент больше
        // не рисует звёзды, которых нет в БД.
        claimBonusGrant('daily');
        localStorage.setItem('onyx_last_daily_claim', new Date().getTime().toString());
        closeModalWindow();
    } else if (modalActionType === "subscribe") {
        // Открытие ссылки в новой вкладке
        window.open('https://t.me/onyx_reactor_channel', '_blank');
        
        // Обновление состояния подписки
        isSubscribed = true;
        
        // Начисление награды: +15 ⭐ в bonus_stars на СЕРВЕРЕ (разово).
        claimBonusGrant('subscribe');
        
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

// Начисление РАЗОВОГО бонуса на СЕРВЕРЕ (в bonus_stars) + синхронизация UI.
// Раньше такие награды прибавлялись только в UI (`currentStars += 15`), из-за
// чего на экране появлялись «фантомные» звёзды: сервер о них не знал и
// отказывал в платном прокруте («Недостаточно звезд для прокрута»).
// Теперь источник правды один — POST /api/bonus/claim, а баланс берём
// из ответа (new_balance = balance + bonus_stars).
async function claimBonusGrant(grantType) {
    try {
        const data = await apiFetch('/api/bonus/claim', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ grant: grantType })
        });
        if (data && typeof data.new_balance !== 'undefined') {
            currentStars = normalizeStars(data.new_balance);
        }
    } catch (e) {
        console.warn('Бонус не начислен на сервере:', grantType, e);
    }
    if (typeof updateStarsDisplay === 'function') updateStarsDisplay();
    return currentStars;
}

function performSubscribeTask(btn) {
    if (isSubscribed) {
        openModalWindow("СТАТУС", "Вы уже подписаны на канал ONYX!", "ЗАКРЫТЬ", "close");
        return;
    }
    isSubscribed = true;
    // +15 ⭐ начисляет СЕРВЕР в bonus_stars (разово, идемпотентно) — клиент
    // больше не рисует звёзды, которых нет в БД.
    claimBonusGrant('subscribe');
    if (btn) {
        btn.innerText = "Готово";
        btn.style.background = "rgba(0, 255, 166, 0.2)";
        btn.style.color = "#00ffa6";
        btn.style.border = "0.5px solid #00ffa6";
    }
    openModalWindow("ПОДПИСКА", "🔥 Подписка подтверждена! Получено +15 Stars.", "ОТЛИЧНО", "close");
}

async function startReactor() { // 1. ДОБАВЛЕН async!
    // Кнопка «Крутить» — средний (medium) тактильный отклик.
    triggerHaptic('medium');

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
        currentStars = normalizeStars(serverData.new_balance);
    } else {
        // Если сервер не вернул баланс, списываем визуально
        currentStars -= price;
    }
    if (typeof updateStarsDisplay === 'function') {
        updateStarsDisplay();
    } else {
        document.getElementById('stars-value').innerText = formatStars(currentStars);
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
    // Выигрыш в рулетке / выпадение предмета — праздничный (success) отклик.
    triggerHaptic('success');

    const container = document.querySelector(".reactor-space.roulette-v2");
    if (container) triggerParticleExplosion(container);
    
    // Берём готовый текст сообщения от бэкенда (или подставляем запасной вариант)
    const winMessage = window.lastSpinResult?.message || ("Вам начислено " + sector.label + "!");
    
    if (sector.type === 'stars') {
        // Берём точный баланс с сервера (звёзды уже прибавлены на бэкенде)
        if (typeof window.lastSpinResult?.new_balance === 'number') {
            currentStars = normalizeStars(window.lastSpinResult.new_balance);
            if (typeof updateStarsDisplay === 'function') updateStarsDisplay();
        } else {
            // Локально звёзды НЕ начисляем: выдать их может только сервер
            // (иначе UI показывал «фантомный» баланс и прокрут отклонялся).
            if (typeof loadUserBalance === 'function') loadUserBalance();
        }

        // Задача 1: плашка с точным количеством выпавших звёзд из ответа API.
        // Например: "Вы выиграли +15 ⭐!"
        const amount = window.lastSpinResult?.amount;
        // Показываем ЦЕЛОЕ число звёзд (+15, а не +15.66): сервер начисляет
        // только целые значения, но подстраховываемся от legacy-хвостов.
        const exactStarsMsg = (typeof amount === 'number')
            ? `Вы выиграли +${normalizeStars(amount)} ⭐!`
            : winMessage;
        openModalWindow("Вы выиграли!", exactStarsMsg, "Забрать приз", "claim_prize", sector);
    } else if (sector.type === 'ticket') {
        if (typeof window.lastSpinResult?.new_balance === 'number') {
            currentStars = normalizeStars(window.lastSpinResult.new_balance);
            if (typeof updateStarsDisplay === 'function') updateStarsDisplay();
        } else {
            // См. выше: баланс — только с сервера, без локальных начислений.
            if (typeof loadUserBalance === 'function') loadUserBalance();
        }
        openModalWindow("Вы выиграли!", winMessage, "Забрать приз", "claim_prize", sector);
    } else if (sector.type === 'nft') {
        // Для NFT-подарка баланс уже списан сервером за прокрут
        if (typeof window.lastSpinResult?.new_balance === 'number') {
            currentStars = normalizeStars(window.lastSpinResult.new_balance);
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

// Длительность затухания уходящего экрана (по ТЗ 100-150 мс): пока она идёт,
// старая страница ещё отрисована (.page-leaving), а новая ещё скрыта, поэтому
// «всплытие» новой стартует уже после полного затухания предыдущей.
const PAGE_FADE_MS = 130;
let pageTransitionTimer = null;

// Подсветка нижнего меню (Bottom Nav). Вынесено из navigateTo: меню должно
// реагировать мгновенно, а страницы переключаются с плавным переходом.
function setActiveNavItem(pageId) {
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
}

function navigateTo(pageId) {
    // Нижнее меню (Bottom Nav) и переходы между экранами — лёгкая вибрация.
    triggerHaptic('light');

    const targetPage = document.getElementById(`page-${pageId}`);
    setActiveNavItem(pageId);

    // Экран «Ракета» держит SSE-поток и Canvas-анимацию только пока открыт:
    // на других экранах соединение закрывается, чтобы не жечь мобильный
    // канал и сервер (см. rkOnPageChange в модуле CRYPTO ROCKET).
    if (typeof rkOnPageChange === 'function') rkOnPageChange(pageId);

    const currentPage = document.querySelector('.app-page.active');
    if (!targetPage || targetPage === currentPage) {
        updateNavLens();
        return;
    }

    // Быстрые тапы по меню: отменяем недокрученный переход.
    clearTimeout(pageTransitionTimer);
    document.querySelectorAll('.app-page.page-leaving').forEach(
        (page) => page.classList.remove('page-leaving')
    );

    // Активной страницы уже нет (тап во время перехода) — показываем сразу,
    // иначе экран остался бы пустым на время задержки.
    if (!currentPage) {
        targetPage.classList.add('active');
        updateNavLens();
        return;
    }

    // 1) Сначала плавно скрываем текущую страницу. Класс .page-leaving держит
    //    её отрисованной, иначе display: none оборвал бы transition.
    currentPage.classList.add('page-leaving');
    currentPage.classList.remove('active');

    // 2) Через 100-150 мс включаем .active новой странице: она всплывает снизу
    //    вверх (pageFadeIn + transition .page-view.active в styles.css).
    pageTransitionTimer = setTimeout(() => {
        pageTransitionTimer = null;
        document.querySelectorAll('.app-page.page-leaving').forEach(
            (page) => page.classList.remove('page-leaving')
        );
        targetPage.classList.add('active');
        updateNavLens();
    }, PAGE_FADE_MS);

    updateNavLens();
}

// Единая точка перехода по id контейнера (кнопка «← НА ГЛАВНУЮ» в рефералах,
// openReferrals): делегируем в navigateTo — те же плавные переходы.
function switchScreen(containerId) {
    const container = document.getElementById(containerId);
    if (!container || !container.classList.contains('app-page')) return;
    navigateTo(containerId.replace('page-', ''));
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
    if (modal) {
        modal.classList.add('open');
        // Каскадное появление карточек (stagger): класс снимается и ставится
        // заново, чтобы анимация fadeUp (styles.css) проиграла при каждом
        // открытии инвентаря, а не только при первой отрисовке сетки.
        modal.classList.remove('stagger-in');
        void modal.offsetWidth;
        modal.classList.add('stagger-in');
    }
}

function closeInventory() {
    const modal = document.getElementById('inventory-modal');
    if (modal) modal.classList.remove('open');
}

// Звёзды — ЦЕЛОЧИСЛЕННАЯ валюта: любое значение приводим к int (floor),
// чтобы на экране никогда не появлялось «100.89 ⭐» (баланс, награды, цены).
function normalizeStars(value) {
    const num = Number(value);
    if (!Number.isFinite(num)) return 0;
    return Math.max(0, Math.floor(num));
}

// Готовит число звёзд к показу: всегда целое, с разделителями ("1 250").
function formatStars(value) {
    return normalizeStars(value).toLocaleString('ru-RU');
}

function updateStarsDisplay() {
    // Единая точка нормализации: после любого обновления currentStars
    // (ответ сервера, награда, обмен) в UI попадает только целое число.
    currentStars = normalizeStars(currentStars);
    localStorage.setItem('onyx_stars', String(currentStars));
    const starsValueElem = document.getElementById('stars-value');
    if (starsValueElem) {
        starsValueElem.innerText = formatStars(currentStars);
    }
    const profileStarsElem = document.getElementById('profile-stars');
    if (profileStarsElem) {
        profileStarsElem.innerText = formatStars(currentStars);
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
        grid.style.display = '';  // display: grid задаёт styles.css (.inventory-grid)
        if (emptyState) emptyState.style.display = 'none';
        
        grid.innerHTML = inventory.map((item, index) => {
            // Получаем точный путь к PNG через нашу единую функцию
            const imageSrc = getImageUrl(item.iconPath);
            
            // Иконка строго классами (.item-icon): размеры ограничивает CSS
            // (max 80x80, object-fit: contain) — картинка не растягивает карточку.
            let assetHtml = '';
            if (!imageSrc) {
                console.error(`Missing or broken iconPath for item: ${item.label} (Index: ${index})`, item);
                assetHtml = `<div class="item-icon placeholder-item"></div>`;
            } else {
                assetHtml = `<img src="${imageSrc}" class="item-icon" alt="${item.label}" onerror="this.outerHTML='<div class=&quot;item-icon placeholder-item&quot;></div>'">`;
            }
            
            // Кнопки продажи/подарка работают только по СЕРВЕРНОМУ id предмета
            // (serverId из GET /api/inventory) — по нему эндпоинты sell/transfer
            // идентифицируют владельца и статус. Локальные demo-предметы без
            // serverId остаются с legacy-кнопками (Обменять/Вывести).
            // Стили кнопок — только классами (.btn-item-sell/.btn-item-gift/.btn-item-ghost).
            let actionsHtml = '';
            if (item.serverId) {
                const sellPrice = normalizeStars(item.sellPrice);
                actionsHtml = `
                        <button class="btn-item-sell" onclick="confirmSellItem(${item.serverId})">💰 Продать за ${sellPrice} ⭐</button>
                        <button class="btn-item-gift" onclick="openGiftModal(${item.serverId})">🎁 Подарить другу</button>
                `;
            } else {
                actionsHtml = `
                        <button class="btn-item-sell" onclick="exchangeItem('${item.id}')">Обменять</button>
                        <button class="btn-item-ghost" onclick="withdrawItem('${item.id}')">Вывести</button>
                `;
            }

            const safeLabel = String(item.label || '').replace(/"/g, '&quot;');
            return `
                <div class="inventory-card" data-server-id="${item.serverId || ''}">
                    ${assetHtml}
                    <div class="inventory-item-name" title="${safeLabel}">${safeLabel}</div>
                    <div class="inventory-actions">${actionsHtml}</div>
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

        // Ключ предмета для сверки локальной записи с серверной.
        const itemKey = (itemId, label) => (itemId || label) + '|' + label;

        data.inventory.forEach(serverItem => {
            const isNft = serverItem.icon_path && String(serverItem.icon_path).indexOf('_nft') !== -1;
            const key = itemKey(serverItem.item_id, serverItem.label);
            let exists = seen.has(key);
            // Старые локальные предметы без item_id — сверяем по label
            let legacyMatch = null;
            if (!exists) {
                legacyMatch = inventory.find(it => it.label === serverItem.label) || null;
                exists = !!legacyMatch;
            }
            if (exists) {
                // Допишем серверные поля (serverId/sellPrice) в УЖЕ сохранённую
                // запись — без них карточка не получила бы кнопки Продажи/Подарка
                // (например, если предмет был в localStorage до этого обновления).
                const target = legacyMatch ||
                    inventory.find(it => itemKey(it.item_id, it.label) === key);
                if (target && typeof serverItem.id === 'number') {
                    target.serverId = serverItem.id;
                    target.item_id = serverItem.item_id;
                    target.sellPrice = serverItem.sell_price;
                }
                return;
            }
            inventory.push({
                id: 'item_' + (serverItem.item_id || 'nft') + '_' +
                    Date.now() + '_' + Math.floor(Math.random() * 1000),
                // Серверный id (user_inventory.id) — по нему работают
                // POST /api/inventory/sell и /api/inventory/transfer.
                serverId: typeof serverItem.id === 'number' ? serverItem.id : null,
                // Фиксированная цена продажи (Star) — показывает кнопку «Продать».
                sellPrice: typeof serverItem.sell_price === 'number' ? serverItem.sell_price : 0,
                type: isNft ? 'nft' : (serverItem.type || 'nft'),
                label: serverItem.label,
                item_id: serverItem.item_id,
                iconPath: serverItem.icon_path,
                emoji: serverItem.emoji || '🎁',
                value: (typeof serverItem.stars_value === 'number' && serverItem.stars_value > 0)
                    ? serverItem.stars_value
                    : 1
            });
            seen.add(key);
        });

        localStorage.setItem('inventory', JSON.stringify(inventory));
        if (typeof renderInventory === 'function') renderInventory();
        console.log('Инвентарь синхронизирован с сервера:', data.inventory.length);
    } catch (e) {
        console.warn('Не удалось загрузить инвентарь с сервера:', e);
    }
}

// ==========================================
// ПРОДАЖА И ПЕРЕДАЧА (ПОДАРОК) ПРЕДМЕТОВ
// ==========================================
// Оба действия идут ТОЛЬКО через сервер (атомарность + анти-фрод):
//   POST /api/inventory/sell      { inventory_item_id }
//   POST /api/inventory/transfer  { inventory_item_id, target_user_id }
// Скрытая механика откупа (donation_bank / buyback_cost) клиенту неизвестна.

// Объект/индекс предмета в localStorage по СЕРВЕРНОМУ id.
function _findInventoryByServerId(serverId) {
    let inventory = [];
    try {
        const stored = localStorage.getItem('inventory');
        if (stored) inventory = JSON.parse(stored);
    } catch (e) {
        inventory = [];
    }
    if (!Array.isArray(inventory)) inventory = [];
    const index = inventory.findIndex(it => it.serverId === serverId);
    return { inventory, index, item: index > -1 ? inventory[index] : null };
}

// После успешной продажи/подарка: удаляем карточку из сетки инвентаря
// (localStorage + renderInventory) — серверный предмет уже не 'active'.
function _removeInventoryCardByServerId(serverId) {
    const found = _findInventoryByServerId(serverId);
    if (found.index > -1) {
        found.inventory.splice(found.index, 1);
        localStorage.setItem('inventory', JSON.stringify(found.inventory));
    }
    if (typeof renderInventory === 'function') renderInventory();
}

// Обновление баланса в шапке: сервер всегда отдаёт новый суммарный
// баланс (paid + bonus) в new_balance — доверяем ему, затем тихо
// сверяемся с GET /api/user на случай параллельных событий.
function _applyServerBalance(newBalance) {
    if (typeof newBalance === 'number' && Number.isFinite(newBalance)) {
        currentStars = normalizeStars(newBalance);
        updateStarsDisplay();
    }
    if (typeof loadUserBalance === 'function') {
        try { loadUserBalance(); } catch (e) { /* ignore */ }
    }
}

// --- ПРОДАЖА: подтверждение в модалке -> POST /api/inventory/sell ---
let pendingSellItem = null;  // { serverId, label, sellPrice }

function confirmSellItem(serverId) {
    // Кнопка «Продать» — средний тактильный отклик.
    triggerHaptic('medium');
    const found = _findInventoryByServerId(serverId);
    if (!found.item) {
        if (typeof showStreakToast === 'function') showStreakToast('Предмет не найден в инвентаре');
        return;
    }
    const sellPrice = normalizeStars(found.item.sellPrice);
    pendingSellItem = {
        serverId: serverId,
        label: found.item.label || 'предмет',
        sellPrice: sellPrice,
    };
    // Единое окно подтверждения приложения (модалка #modal-window).
    openModalWindow(
        'ПРОДАТЬ ПРЕДМЕТ?',
        `Продать «${found.item.emoji || '🎁'} ${pendingSellItem.label}» проекту ` +
        `за <b style="color:#a855f7">${formatStars(sellPrice)} ⭐</b>?<br><br>` +
        `Предмет исчезнет из инвентаря, звёзды зачислятся сразу.`,
        `💰 ПРОДАТЬ ЗА ${formatStars(sellPrice)} ⭐`,
        'sell_item_confirm'
    );
}

// Вызывается из handleModalAction() при подтверждении в модалке.
async function executeSellItem() {
    if (!pendingSellItem) return;
    const { serverId, label, sellPrice } = pendingSellItem;
    pendingSellItem = null;
    try {
        const data = await apiFetch('/api/inventory/sell', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ inventory_item_id: serverId }),
        });
        if (!data || data.status !== 'success') {
            if (typeof showStreakToast === 'function')
                showStreakToast((data && data.message) || 'Не удалось продать предмет');
            return;
        }
        _removeInventoryCardByServerId(serverId);
        _applyServerBalance(data.new_balance);
        triggerHaptic('success');
        if (typeof showStreakToast === 'function')
            showStreakToast(`💰 «${label}» продан за ${formatStars(sellPrice)} ⭐!`);
    } catch (e) {
        if (typeof showStreakToast === 'function')
            showStreakToast((e && e.message) ? e.message : 'Ошибка при продаже');
    }
}

// Экспорт для inline-обработчиков index.html / renderInventory
window.confirmSellItem = confirmSellItem;

// --- ПОДАРОК: модалка с вводом Telegram ID / выбором из рефералов ---
let pendingGiftItem = null;  // { serverId, label }
let giftFriendsLoaded = false;

function openGiftModal(serverId) {
    // Кнопка «Подарить» — средний тактильный отклик.
    triggerHaptic('medium');
    const found = _findInventoryByServerId(serverId);
    if (!found.item) {
        if (typeof showStreakToast === 'function') showStreakToast('Предмет не найден в инвентаре');
        return;
    }
    pendingGiftItem = { serverId: serverId, label: found.item.label || 'предмет' };

    const titleEl = document.getElementById('gift-modal-title');
    if (titleEl) titleEl.innerText =
        '🎁 Подарить: ' + (found.item.emoji || '🎁') + ' ' + pendingGiftItem.label;
    const inputEl = document.getElementById('gift-target-id');
    if (inputEl) inputEl.value = '';
    const selectEl = document.getElementById('gift-friend-select');
    if (selectEl) selectEl.innerHTML = '<option value="">— выберите друга-реферала —</option>';
    const resultEl = document.getElementById('gift-result');
    if (resultEl) resultEl.innerText = '';

    const modal = document.getElementById('gift-modal');
    if (modal) modal.classList.add('open');

    loadGiftFriendOptions();
}

function closeGiftModal() {
    const modal = document.getElementById('gift-modal');
    if (modal) modal.classList.remove('open');
}

// Друзья для выбора — список приглашённых из /api/referrals/stats.
async function loadGiftFriendOptions() {
    if (giftFriendsLoaded) return;
    try {
        const data = await apiFetch('/api/referrals/stats', { method: 'GET' });
        const selectEl = document.getElementById('gift-friend-select');
        if (!selectEl || !data || data.status !== 'success') return;
        const friends = Array.isArray(data.friends) ? data.friends : [];
        selectEl.innerHTML = '<option value="">— выберите друга-реферала —</option>' +
            friends.map(function (f) {
                return `<option value="${f.user_id}">${(f.display_name || ('user ' + f.user_id))} · ${f.user_id}</option>`;
            }).join('');
        giftFriendsLoaded = true;
    } catch (e) {
        console.warn('[GIFT] friends load failed:', e);
    }
}

async function submitGiftItem() {
    if (!pendingGiftItem) { closeGiftModal(); return; }

    // Приоритет: ручной ввод Telegram ID; если пусто — выбор из рефералов.
    const inputEl = document.getElementById('gift-target-id');
    const selectEl = document.getElementById('gift-friend-select');
    const raw = ((inputEl && inputEl.value) ? inputEl.value : '').trim() ||
                ((selectEl && selectEl.value) ? selectEl.value : '');
    const targetUserId = Number(raw);

    const setHint = function (text, isError) {
        const el = document.getElementById('gift-result');
        if (!el) return;
        el.innerText = text;
        // Цвет — классом (.gift-result.ok в styles.css), без inline-стилей.
        el.classList.toggle('ok', !isError);
    };

    if (!Number.isInteger(targetUserId) || targetUserId <= 0) {
        setHint('Укажите Telegram ID получателя (целое число) или выберите друга из списка.', true);
        return;
    }
    if (targetUserId === getUserId()) {
        setHint('Нельзя подарить предмет самому себе 😉', true);
        return;
    }

    const serverId = pendingGiftItem.serverId;
    const label = pendingGiftItem.label;
    const btn = document.getElementById('gift-submit-btn');
    if (btn) btn.disabled = true;
    try {
        const data = await apiFetch('/api/inventory/transfer', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                inventory_item_id: serverId,
                target_user_id: targetUserId,
            }),
        });
        if (!data || data.status !== 'success') {
            setHint((data && data.message) || 'Не удалось отправить подарок', true);
            return;
        }
        pendingGiftItem = null;
        closeGiftModal();
        _removeInventoryCardByServerId(serverId);
        _applyServerBalance(data.new_balance);
        triggerHaptic('success');
        if (typeof showStreakToast === 'function')
            showStreakToast(`🎁 «${label}» подарен! Друг получит уведомление.`);
    } catch (e) {
        setHint((e && e.message) ? e.message : 'Ошибка при отправке подарка', true);
    } finally {
        if (btn) btn.disabled = false;
    }
}

window.openGiftModal = openGiftModal;
window.closeGiftModal = closeGiftModal;
window.submitGiftItem = submitGiftItem;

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
        
        triggerHaptic('success');
        
        renderInventory();
        
        openModalWindow("ОБМЕН ЗАВЕРШЕН", `Предмет ${item.label} успешно обменен на ${normalizeStars(value)} ⭐️!`, "ОТЛИЧНО", "close");
    }
}

function withdrawItem(id) {
    triggerHaptic('medium');
    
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
    // Кнопка «Купить» — средний тактильный отклик.
    triggerHaptic('medium');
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
                    triggerHaptic('success');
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
    // Кнопка «Купить» (пополнение баланса) — средний тактильный отклик.
    triggerHaptic('medium');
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
                    triggerHaptic('success');
                    currentStars += amount;
                    if (typeof updateStarsDisplay === 'function') {
                        updateStarsDisplay();
                    } else {
                        const starsValElem = document.getElementById('stars-value');
                        if (starsValElem) {
                            starsValElem.innerText = formatStars(currentStars);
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
                    starsValElem.innerText = formatStars(currentStars);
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
        starsElem.innerText = formatStars(currentStars);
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
    triggerHaptic('light');
    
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
    triggerHaptic('light');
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
loadStreakState(); // GET /api/user/me: реальный баланс из БД + состояние ежедневной серии
renderInventory();
loadInventoryFromServer(); // Запрашиваем /api/inventory и мержим серверный инвентарь NFT
// ==========================================
// ЛОГИКА ЗАДАНИЯ "ПРИГЛАСИ ДРУГА" (tasks.js)
// ==========================================

// Инициализация при загрузке скрипта
if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initReferrals);
} else {
    initReferrals();
}

// ==========================================================
// 🤝 РЕФЕРАЛЬНАЯ СИСТЕМА — СЕРВЕРНАЯ ЛОГИКА
// Источник правды — backend:
//   GET  /api/referrals/stats            (hero, друзья, ссылка)
//   GET  /api/referral/link              (ссылка + текст для шаринга)
//   POST /api/referrals/claim-milestone  (бонус каждые N друзей)
// Анти-фрод: все запросы идут с заголовком X-Telegram-Init-Data
// (см. apiFetch) — сервер идентифицирует игрока ПОДПИСАННЫМ initData,
// чужую статистику/ссылку через параметры получить нельзя.
// ==========================================================

// Кэш последней статистики (мгновенная отрисовка при повторном открытии)
let referralStats = null;
let referralStatsLoading = false;

async function initReferrals() {
    // Наличие реферального кода в URL — только для приветственного модала.
    // Реальная атрибуция — на бэкенде из ПОДПИСАННОГО initData / deep-link
    // /start (см. bot.py + security.py), клиентский код не является доверием.
    const urlParams = new URLSearchParams(window.location.search);
    let hasRef = urlParams.has('ref') || urlParams.has('tgWebAppStartParam') || urlParams.has('startapp');

    try {
        if (window.Telegram && window.Telegram.WebApp && window.Telegram.WebApp.initDataUnsafe && window.Telegram.WebApp.initDataUnsafe.start_param) {
            hasRef = true;
        }
    } catch (e) {
        console.warn("Telegram WebApp API не доступен или ошибка парсинга:", e);
    }

    if (hasRef && !sessionStorage.getItem('onyx_ref_counted')) {
        sessionStorage.setItem('onyx_ref_counted', 'true');
        setTimeout(() => {
            if (typeof openModalWindow === 'function') {
                openModalWindow("УСПЕШНЫЙ ПЕРЕХОД", "Вы перешли по реферальной ссылке! Откройте игру, чтобы получить приветственный бонус.", "ОТЛИЧНО", "close");
            }
        }, 1200);
    }

    updateReferralUI();
    // Ленивая загрузка статистики (не блокирует запуск приложения)
    loadReferralStats().catch(function (e) {
        console.warn('Referral stats (lazy) недоступны:', e);
    });
}

// Хелпер: показывает статусный тост (переиспользует streak-toast элемент).
function showToast(text) {
    if (typeof showStreakToast === 'function') showStreakToast(text);
}

// Функция обновления интерфейса карточки реферального задания (Квесты).
// Данные берутся из серверной статистики (referralStats), а не из localStorage.
function updateReferralUI() {
    const titleElem = document.getElementById('task-ref-title');
    const buttonElem = document.getElementById('btn-ref-action');
    const rewardElem = document.getElementById('task-ref-reward');

    if (!titleElem || !buttonElem) return;

    const invited = (referralStats && referralStats.total_invited) || 0;
    const nextAt = (referralStats && referralStats.next_milestone_at) || 2;
    const canClaim = !!(referralStats && referralStats.can_claim_milestone);

    if (canClaim) {
        titleElem.innerText = "Доступен бесплатный прокрут";
        rewardElem.innerText = "РЕФЕРАЛЬНЫЙ БОНУС";
        buttonElem.innerText = "Крутить!";
        buttonElem.style.background = "rgba(0, 255, 166, 0.2)";
        buttonElem.style.color = "#00ffa6";
        buttonElem.style.borderColor = "#00ffa6";
    } else {
        titleElem.innerText = `Пригласи друга (${invited}/${nextAt})`;
        rewardElem.innerText = "Бесплатный прокрут";
        buttonElem.innerText = "Пригласить";
        buttonElem.style.background = "rgba(255, 255, 255, 0.1)";
        buttonElem.style.color = "#ffffff";
        buttonElem.style.borderColor = "rgba(255, 255, 255, 0.2)";
    }
}

// Основной обработчик кнопки реферального задания в Квестах.
function handleReferralAction() {
    if (referralStats && referralStats.can_claim_milestone) {
        // Milestone готов — забираем бесплатный прокрут
        claimReferralMilestone();
    } else {
        // Открываем экран Referrals (там копирование/шаринг ссылки)
        openReferrals();
    }
}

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
    
    // Тактильный фидбек для Telegram («Крутить»).
    triggerHaptic('medium');
    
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
window.openReferrals = openReferrals;
window.copyReferralLink = copyReferralLink;
window.shareReferralLink = shareReferralLink;
window.claimReferralMilestone = claimReferralMilestone;
window.loadReferralStats = loadReferralStats;

// Ежедневная серия (streaks): модалка, получение награды, синхронизация.
window.openStreakModal = openStreakModal;
window.closeStreakModal = closeStreakModal;
window.claimStreak = claimStreak;
window.loadStreakState = loadStreakState;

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
// 🔥 ЕЖЕДНЕВНАЯ СЕРИЯ (DAILY STREAK) — СЕРВЕРНАЯ ЛОГИКА
// ==========================================
// Источник правды — backend: GET /api/user/me (streak_days, can_claim_streak,
// streak_rewards) и POST /api/streak/claim (начисление Stars на баланс).
// Переменные состояния (streakDays / canClaimStreak / streakRewards) объявлены
// в начале файла вместе с остальными глобальными переменными.
// Тактильный отклик Telegram для ежедневной серии: делегирует общему хелперу
// triggerHaptic() и дополнительно умеет 'error' (уведомление об ошибке).
function streakHaptic(type) {
    if (type === 'error') {
        try {
            const tg = window.Telegram && window.Telegram.WebApp;
            if (tg && tg.HapticFeedback) tg.HapticFeedback.notificationOccurred('error');
        } catch (e) { /* HapticFeedback недоступен */ }
        return;
    }
    triggerHaptic(type);
}

// Русское склонение слова «день» для текста серии.
function pluralDays(n) {
    const mod10 = n % 10;
    const mod100 = n % 100;
    if (mod10 === 1 && mod100 !== 11) return 'день';
    if (mod10 >= 2 && mod10 <= 4 && (mod100 < 10 || mod100 >= 20)) return 'дня';
    return 'дней';
}

// Применяет состояние серии, полученное с сервера (/api/user/me).
function applyStreakState(user) {
    if (!user) return;
    if (typeof user.streak_days !== 'undefined') {
        streakDays = parseInt(user.streak_days, 10) || 0;
    }
    if (typeof user.can_claim_streak !== 'undefined') {
        canClaimStreak = user.can_claim_streak === true;
    }
    if (Array.isArray(user.streak_rewards) && user.streak_rewards.length) {
        streakRewards = user.streak_rewards.map(function (v) { return parseInt(v, 10) || 0; });
    }
    streakStateLoaded = true;
    updateStreakUI();
}

// Обновляет бейдж под LIVE-тикером и подпись карточки в главном меню.
function updateStreakUI() {
    const countElem = document.getElementById('streak-live-count');
    if (countElem) countElem.innerText = streakDays;

    const badge = document.getElementById('streak-live-badge');
    if (badge) badge.classList.toggle('can-claim', canClaimStreak);

    const cardSub = document.getElementById('streak-card-sub');
    if (cardSub) {
        cardSub.innerText = canClaimStreak
            ? 'Награда за сегодня ждёт тебя! 🎁'
            : 'Заходи каждый день за Stars';
    }

    updateStreakModalState();
}

// Приводит кнопку и подпись серии в модалке в соответствие с состоянием.
function updateStreakModalState() {
    const btn = document.getElementById('btn-claim-streak');
    if (btn) {
        btn.disabled = !canClaimStreak || isClaimingStreak;
        btn.classList.toggle('claimed', !canClaimStreak);
        btn.innerText = canClaimStreak ? 'ЗАБРАТЬ НАГРАДУ ⭐' : 'ЗАБРАНО СЕГОДНЯ';
    }

    const progress = document.getElementById('streak-progress-text');
    if (progress) {
        progress.innerText = streakDays > 0
            ? ('Серия: ' + streakDays + ' ' + pluralDays(streakDays) + ' подряд')
            : 'Серия ещё не начата';
    }
}

// Рисует сетку 7 дней: полученные — с галочкой ✓, текущий — со свечением.
function renderStreakDaysGrid() {
    const grid = document.getElementById('streak-days-grid');
    if (!grid) return;
    grid.innerHTML = '';

    const total = streakRewards.length || DEFAULT_STREAK_REWARDS.length;
    // Текущий день в цикле награды: если награда доступна — следующий день,
    // иначе — день, за который награда уже получена (день 7+ = последняя ячейка).
    const currentDay = Math.min(canClaimStreak ? streakDays + 1 : streakDays, total);

    for (let i = 0; i < total; i++) {
        const day = i + 1;
        const reward = (typeof streakRewards[i] !== 'undefined')
            ? streakRewards[i]
            : DEFAULT_STREAK_REWARDS[DEFAULT_STREAK_REWARDS.length - 1];
        const claimed = canClaimStreak ? day < currentDay : day <= currentDay;

        const cell = document.createElement('div');
        cell.className = 'streak-day';
        if (claimed) cell.classList.add('claimed');
        if (day === currentDay) cell.classList.add('current');
        if (day === total) cell.classList.add('streak-day-final');

        const label = document.createElement('span');
        label.className = 'streak-day-label';
        label.innerText = 'День ' + day;

        const rewardElem = document.createElement('span');
        rewardElem.className = 'streak-day-reward';
        rewardElem.innerText = reward;
        const star = document.createElement('span');
        star.className = 'streak-day-star';
        star.innerText = '⭐';
        rewardElem.appendChild(star);

        cell.appendChild(label);
        cell.appendChild(rewardElem);

        if (claimed) {
            const check = document.createElement('span');
            check.className = 'streak-day-check';
            check.innerText = '✓';
            cell.appendChild(check);
        }

        grid.appendChild(cell);
    }
}

function openStreakModal() {
    streakHaptic('light');
    renderStreakDaysGrid();
    updateStreakModalState();
    const modal = document.getElementById('streak-modal');
    if (modal) modal.classList.add('open');
    // Если состояние ещё не подтянуто с сервера — запрашиваем его.
    if (!streakStateLoaded) loadStreakState();
}

function closeStreakModal() {
    const modal = document.getElementById('streak-modal');
    if (modal) modal.classList.remove('open');
}

// Праздничный тост после получения награды (сам скрывается через 3.2 c).
function showStreakToast(text) {
    let toast = document.getElementById('streak-toast');
    if (!toast) {
        toast = document.createElement('div');
        toast.id = 'streak-toast';
        toast.className = 'streak-toast';
        document.body.appendChild(toast);
    }
    toast.innerText = text;
    toast.classList.remove('show');
    void toast.offsetWidth; // перезапуск CSS-анимации появления
    toast.classList.add('show');

    if (toast._hideTimer) clearTimeout(toast._hideTimer);
    toast._hideTimer = setTimeout(function () {
        toast.classList.remove('show');
    }, 3200);
}

// Загружает баланс + состояние серии одним запросом GET /api/user/me.
async function loadStreakState() {
    try {
        const data = await apiFetch('/api/user/me', { method: 'GET' });
        if (data && data.status === 'success' && data.user) {
            if (typeof data.user.balance !== 'undefined') {
                currentStars = normalizeStars(data.user.balance);
                localStorage.setItem('onyx_stars', String(currentStars));
                updateStarsDisplay();
            }
            applyStreakState(data.user);
            return true;
        }
    } catch (e) {
        console.warn('Не удалось получить состояние серии с сервера:', e);
    }

    // Fallback: старый эндпоинт /api/user (баланс без полей серии).
    await loadUserBalance();
    return false;
}

// Автопоказ модалки при запуске, если награда за сегодня ещё не забрана.
// tries ограничивает число повторов, если сервер недоступен.
function maybeAutoOpenStreakModal(tries) {
    const attempt = tries || 0;
    if (streakAutoShown) return;

    if (!streakStateLoaded) {
        if (attempt >= 3) return;
        loadStreakState().then(function () {
            maybeAutoOpenStreakModal(attempt + 1);
        });
        return;
    }

    if (canClaimStreak) {
        streakAutoShown = true;
        openStreakModal();
    }
}

// Получение ежедневной награды: POST /api/streak/claim.
async function claimStreak() {
    if (isClaimingStreak) return;

    if (!canClaimStreak) {
        showStreakToast('Награда за сегодня уже забрана 🔥');
        streakHaptic('error');
        return;
    }

    isClaimingStreak = true;
    updateStreakModalState();
    streakHaptic('medium');

    try {
        const data = await apiFetch('/api/streak/claim', { method: 'POST' });

        if (!data || data.status !== 'success') {
            throw new Error((data && data.message) || 'Не удалось получить награду');
        }

        const reward = Number(data.reward_stars) || 0;
        streakDays = Number(data.streak_days) || (streakDays + 1);
        canClaimStreak = false;
        streakStateLoaded = true;

        if (typeof data.new_balance !== 'undefined') {
            currentStars = normalizeStars(data.new_balance);
            localStorage.setItem('onyx_stars', String(currentStars));
            updateStarsDisplay();
        }

        updateStreakUI();
        renderStreakDaysGrid();

        // Праздник: конфетти в модалке + тост + тактильный отклик.
        const content = document.querySelector('#streak-modal .streak-modal-content');
        if (content && typeof triggerConfetti === 'function') {
            triggerConfetti(content);
        }
        showStreakToast('🔥 +' + reward + ' Stars зачислено! Серия: ' + streakDays + ' ' + pluralDays(streakDays));
        streakHaptic('success');
    } catch (e) {
        console.warn('Ошибка получения ежедневной награды:', e);

        if (e && e.status === 400) {
            // Сервер: награда за сегодня уже получена — синхронизируем UI.
            canClaimStreak = false;
            streakStateLoaded = true;
            updateStreakUI();
            renderStreakDaysGrid();
            showStreakToast('Награда за сегодня уже забрана 🔥');
        } else {
            showStreakToast((e && e.message) ? e.message : 'Ошибка получения награды');
        }
        streakHaptic('error');
    } finally {
        isClaimingStreak = false;
        updateStreakModalState();
    }
}

// ==========================================
// DAILY REWARD LOGIC
// ==========================================
function checkDailyReward() {
    // Серверная ежедневная серия заменила legacy localStorage-бонус:
    // показываем модалку «Ежедневный бонус», если can_claim_streak === true
    // (награда начисляется сервером через POST /api/streak/claim).
    if (typeof maybeAutoOpenStreakModal === 'function') {
        maybeAutoOpenStreakModal();
        return;
    }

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

// ==========================================
// 🤝 РЕФЕРАЛЬНАЯ ПРОГРАММА — МОДУЛЬ ВИДЖЕТА
// ==========================================
// Ключевой принцип: ссылка генерируется КЛИЕНТОМ из подписанного
// initDataUnsafe (Telegram WebApp SDK) МГНОВЕННО, без ожидания бэкенда,
// чтобы пользователь никогда не видел "Загрузка...".
// Серверные данные — для списка друзей / баланса; ссылка всегда доступна.

// Жёстко заданный @username бота. Если index.html / env задаёт иной —
// переопределится window.TELEGRAM_BOT_USERNAME (опционально).
const REF_BOT_USERNAME =
    (typeof window !== 'undefined' && window.TELEGRAM_BOT_USERNAME)
    ? window.TELEGRAM_BOT_USERNAME
    : 'GameOnyx_bot';

// Безопасный текст-заглушка, если приложение открыто вне Telegram
// (нет initDataUnsafe.user). Используется вместо исключения.
const REF_LINK_FALLBACK = 'Откройте через Telegram';

/**
 * Безопасная генерация реферальной ссылки.
 *
 * Гарантии (почему функция не может ничего сломать):
 *   • НИКОГДА не бросает исключение — любая ошибка превращается во фоллбэк;
 *   • НИКОГДА не ходит в сеть — значит, не может «подвесить» splash/старт
 *     приложения или переключение экранов (switchScreen);
 *   • initDataUnsafe.user.id добывается безопасной цепочкой проверок
 *     (без опциональной цепочки, чтобы работать и в старых WebView).
 *
 * @param {number|null} [forceUserId] — (debug) принудительный ID пользователя.
 * @returns {string} 'https://t.me/<bot>/app?startapp=ref_<userId>'
 *                   либо фоллбэк 'Откройте через Telegram'.
 */
function getReferralLink(forceUserId) {
    try {
        const userId = forceUserId ||
            (typeof window !== 'undefined'
                && window.Telegram
                && window.Telegram.WebApp
                && window.Telegram.WebApp.initDataUnsafe
                && window.Telegram.WebApp.initDataUnsafe.user
                && window.Telegram.WebApp.initDataUnsafe.user.id);

        const numericId = Number(userId);

        if (!userId || !Number.isFinite(numericId) || numericId <= 0) {
            console.warn('[REFERRAL] user id отсутствует или некорректен — ' +
                         'приложение открыто не через Telegram.');
            return REF_LINK_FALLBACK;
        }

        const botUsername = REF_BOT_USERNAME || 'GameOnyx_bot';
        return 'https://t.me/' + botUsername + '/app?startapp=ref_' + numericId;
    } catch (e) {
        // Ничего не пробрасываем наружу: ссылка не должна ломать старт/навигацию.
        console.warn('[REFERRAL] getReferralLink error:', e);
        return REF_LINK_FALLBACK;
    }
}

/** Обратная совместимость: прежнее имя + прежняя сигнатура. */
function generateReferralLink(forceUserId) {
    return getReferralLink(forceUserId);
}

/**
 * Подставляет реферальную ссылку в #ref-link-input прямо сейчас,
 * без ожидания ответа сервера — ссылка мгновенно видна.
 */
function generateAndSetLink() {
    let link = REF_LINK_FALLBACK;
    try {
        link = getReferralLink();
        const input = document.getElementById('ref-link-input');
        if (input) {
            input.value = link;
            // Делаем поле копируемым по клику на случай, если onclick не пробросился.
            input.onclick = function () { copyReferralLink(); };
        }
    } catch (e) {
        console.warn('[REFERRAL] generateAndSetLink error:', e);
    }
    return link;
}

/**
 * Открывает экран «Пригласи друзей».
 *
 * Порядок и изоляция принципиальны: сначала мгновенная (без сети) ссылка
 * из Telegram SDK, затем переключение экрана, затем фоновая загрузка
 * статистики. Каждый шаг обёрнут в try/catch, поэтому любая ошибка не может
 * «подвесить» инициализацию (splash) или заблокировать навигацию.
 */
function openReferrals() {
    // 0) Тактильный отклик (может отсутствовать в старых клиентах).
    triggerHaptic('light');

    // 1) Мгновенно заполняем #ref-link-input значением getReferralLink().
    try {
        generateAndSetLink();
    } catch (e) { /* ссылка никогда не должна ломать навигацию */ }

    // 2) Переключаем страницу.
    try {
        if (typeof switchScreen === 'function') switchScreen('page-referrals');
        else if (typeof navigateTo === 'function') navigateTo('referrals');
    } catch (e) {
        console.warn('[REFERRAL] не удалось переключить экран:', e);
    }

    // 3) Асинхронно подхватываем реальную статистику с сервера (не блокирует UI).
    try {
        if (typeof loadReferralStats === 'function') {
            Promise.resolve(loadReferralStats()).catch(function (e) {
                console.warn('[REFERRAL] не удалось загрузить статистику:', e);
            });
        }
    } catch (e) {
        console.warn('[REFERRAL] loadReferralStats error:', e);
    }
}

/**
 * GET /api/referrals/stats → hero статистика + список друзей + milestone.
 * Ссылка НЕ перезаписывается: generateAndSetLink уже вызвана в openReferrals,
 * а здесь только дополняем UI серверными данными (балансы, друзья).
 */
async function loadReferralStats() {
    const userId = getUserId();
    try {
        const data = await apiFetch('/api/referrals/stats?user_id=' + userId, { method: 'GET' });
        if (data && data.status === 'success') {
            renderReferralScreen(data);
        }
    } catch (e) {
        console.warn('[REFERRAL] /api/referrals/stats error:', e);
    }
}

/**
 * Заполняет UI (hero stats, milestone, список друзей) данными с сервера.
 * @param {object} data  — тело ответа /api/referrals/stats
 */
function renderReferralScreen(data) {
    if (!data) return;

    // --- Hero stats (спецификация: count + total_earned_stars;
    //     total_invited/total_earned — обратная совместимость)
    const friendsEl = document.getElementById('ref-total-friends');
    const earnedEl = document.getElementById('ref-total-earned');
    const friendsCount = Number(
        data.count != null ? data.count : (data.total_invited || 0)) || 0;
    const earnedStars = Number(
        data.total_earned_stars != null ? data.total_earned_stars
                                        : (data.total_earned || 0)) || 0;
    if (friendsEl) friendsEl.textContent = String(friendsCount);
    if (earnedEl) earnedEl.textContent = Math.round(earnedStars);

    // --- Milestone
    const milestoneTitle = document.getElementById('ref-milestone-title');
    const milestoneSub = document.getElementById('ref-milestone-sub');
    const milestoneBtn = document.getElementById('btn-milestone-claim');
    if (milestoneTitle) {
        milestoneTitle.textContent = `Бонус за друзей (${data.milestones_claimed || 0}/∞)`;
    }
    if (milestoneSub && data.next_milestone_at) {
        const remaining = Math.max(data.next_milestone_at - (data.total_invited || 0), 0);
        milestoneSub.textContent = remaining > 0
            ? `Пригласи ещё ${remaining} друга — бесплатный прокрут`
            : 'Награда доступна — забирай!';
    }
    if (milestoneBtn) {
        const canClaim = !!(data.can_claim_milestone);
        milestoneBtn.disabled = !canClaim;
        milestoneBtn.textContent = canClaim ? 'ЗАБРАТЬ' : 'В пути';
        milestoneBtn.style.opacity = canClaim ? '1' : '0.6';
        milestoneBtn.style.cursor = canClaim ? 'pointer' : 'default';
    }

    // --- Список друзей
    renderFriendsList(data.friends || []);

    // --- Обновляем карточку задания в Квестах (если открыта)
    if (typeof updateReferralUI === 'function') updateReferralUI();
}

/** Рендер списка друзей в #ref-friends-list (XSS-safe). */
function renderFriendsList(friends) {
    const list = document.getElementById('ref-friends-list');
    const countBadge = document.getElementById('ref-friends-count');
    if (countBadge) countBadge.textContent = String(friends.length || 0);
    if (!list) return;

    if (!friends || !friends.length) {
        list.innerHTML =
            '<div class="referral-empty">Пока никого 😔<br>' +
            'Пригласи первого друга — получи +100 ⭐</div>';
        return;
    }

    list.innerHTML = friends.map(function (f) {
        const avatar = escapeHtml(f.avatar_url) || '';
        const name = escapeHtml(f.display_name || 'Друг');
        const joined = f.joined_at ? new Date(f.joined_at).toLocaleDateString('ru-RU') : '—';
        const earned = Math.round(Number(f.earned_stars) || 0);
        const avatarTag = avatar
            ? '<img class="referral-friend-avatar" src="' + avatar + '" alt="avatar">'
            : '<div class="referral-friend-avatar referral-friend-placeholder">👤</div>';
        return (
            '<div class="referral-friend-row">' +
            '  ' + avatarTag +
            '  <div class="referral-friend-info">' +
            '    <span class="referral-friend-name">' + name + '</span>' +
            '    <span class="referral-friend-meta">присоединился ' + joined + '</span>' +
            '  </div>' +
            '  <span class="referral-friend-profit">+' + earned + ' ⭐</span>' +
            '</div>'
        );
    }).join('');
}

/** Экранирует строку для безопасного вставления в HTML (XSS-защита). */
function escapeHtml(value) {
    if (value === null || value === undefined) return '';
    return String(value)
        .replace(/&/g, '&amp;').replace(/</g, '&lt;')
        .replace(/>/g, '&gt;').replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

/**
 * Копирует реферальную ссылку в буфер обмена (navigator.clipboard с fallback
 * на execCommand) + тактильный/визуальный отклик. Ссылка мгновенно
 * валидна даже если сервер недоступен.
 */
function copyReferralLink() {
    const link = generateReferralLink();
    const input = document.getElementById('ref-link-input');
    if (input) input.value = link;

    const onCopied = function () {
        triggerHaptic('success');
        if (typeof showStreakToast === 'function') {
            showStreakToast('Ссылка скопирована!');
        } else if (typeof openModalWindow === 'function') {
            openModalWindow('ГОТОВО', 'Реферальная ссылка скопирована.', 'ОТЛИЧНО', 'close');
        } else {
            alert('Ссылка скопирована!');
        }
    };

    if (navigator.clipboard && window.isSecureContext) {
        navigator.clipboard.writeText(link).then(onCopied).catch(function () {
            fallbackCopyText(link, onCopied);
        });
    } else {
        fallbackCopyText(link, onCopied);
    }
}

/** Фоллбэк-копирование через невидимый textarea + document.execCommand. */
function fallbackCopyText(text, onDone) {
    let ta = null;
    try {
        ta = document.createElement('textarea');
        ta.value = text;
        ta.setAttribute('readonly', '');
        ta.style.position = 'fixed';
        ta.style.left = '-999999px';
        ta.style.top = '-999999px';
        document.body.appendChild(ta);
        ta.focus();
        ta.select();
        if (document.execCommand('copy')) {
            if (onDone) onDone();
        } else {
            throw new Error('execCommand failed');
        }
    } catch (e) {
        console.error('[REFERRAL] copy fallback error:', e);
        if (typeof openModalWindow === 'function') {
            openModalWindow('ОШИБКА', 'Не удалось скопировать:\n\n' + text, 'ОК', 'close');
        } else {
            alert('Не удалось скопировать. Ссылка:\n' + text);
        }
        } finally {
        if (ta) ta.remove();
    }
}

/**
 * «Поделиться с друзьями»: формирует нативную Telegram share-ссылку
 *   https://t.me/share/url?url=<referral_url>&text=<share_text>
 * и передаёт её в Telegram.WebApp.openTelegramLink — клиент открывает
 * РОДНОЙ выборник контактов/чатов для отправки приглашения.
 *
 * url внутри share-ссылки кодируется encodeURIComponent: без этого
 * вложенный «?start=ref_...» будет вырезан парсером t.me и приглашение
 * потеряет реферальный код.
 *
 * Фоллбэки: вне Telegram SDK — window.open(t.me share page); при любой
 * ошибке — копирование ссылки в буфер + тост.
 */
async function shareReferralLink() {
    const userId = (typeof getUserId === 'function') ? getUserId() : null;
    if (!userId) {
        if (typeof showStreakToast === 'function') {
            showStreakToast('Откройте приложение через Telegram');
        }
        return;
    }

    const bot = REF_BOT_USERNAME || 'GameOnyx_bot';
    const referralUrl = 'https://t.me/' + bot + '?start=ref_' + userId;
    const shareText = '🎁 Заходи в Onyx, получай +50 Stars при старте и крути рулетку!';
    const shareUrl = 'https://t.me/share/url?url=' +
        encodeURIComponent(referralUrl) +
        '&text=' + encodeURIComponent(shareText);

    try {
        const tg = window.Telegram && window.Telegram.WebApp;
        if (tg && typeof tg.openTelegramLink === 'function') {
            // Нативный шаринг Telegram: шторм выбора контактов/чатов.
            tg.openTelegramLink(shareUrl);
        } else if (typeof window.open === 'function') {
            // Обычный браузер (вне Mini App) — share-страница t.me.
            window.open(shareUrl, '_blank');
        } else {
            throw new Error('openTelegramLink недоступен');
        }
    } catch (e) {
        console.error('[REFERRAL] share error:', e);
        fallbackCopyText(referralUrl, function () {
            if (typeof showStreakToast === 'function') showStreakToast('Ссылка скопирована!');
        });
    }
    // Поделились ссылкой — праздничный тактильный отклик.
    triggerHaptic('success');
}

/** POST /api/referrals/claim-milestone — забрать free spin за порог друзей. */
async function claimReferralMilestone() {
    const btn = document.getElementById('btn-milestone-claim');
    if (btn && btn.disabled) {
        if (typeof showStreakToast === 'function') showStreakToast('Награда пока недоступна 😉');
        return;
    }
    // Кнопка «Забрать» — средний тактильный отклик.
    triggerHaptic('medium');
    try {
        const data = await apiFetch('/api/referrals/claim-milestone', { method: 'POST' });
        if (data && data.status === 'success') {
            if (typeof showStreakToast === 'function') {
                showStreakToast('🎁 Бесплатный прокрут активирован! Крутите рулетку.');
            }
            if (typeof spinRoulette === 'function') spinRoulette('daily');
            else if (typeof navigateTo === 'function') navigateTo('reactor');
            if (typeof loadReferralStats === 'function') setTimeout(loadReferralStats, 1200);
        } else {
            if (typeof showStreakToast === 'function') {
                showStreakToast((data && data.message) || 'Не удалось получить награду');
            }
        }
    } catch (e) {
        console.warn('[REFERRAL] claim-milestone error:', e);
        if (typeof showStreakToast === 'function') {
            showStreakToast((e && e.message) ? e.message : 'Ошибка сервера');
        }
    }
}

// --- Экспорт в window (перекрывает пустые/устаревшие объявления выше) ---
window.getReferralLink = getReferralLink;
window.generateReferralLink = generateReferralLink;
window.openReferrals = openReferrals;
window.loadReferralStats = loadReferralStats;
window.renderReferralScreen = renderReferralScreen;
window.copyReferralLink = copyReferralLink;
window.shareReferralLink = shareReferralLink;
window.claimReferralMilestone = claimReferralMilestone;

// ==========================================================
// 👑 ADMIN PANEL — доступ ТОЛЬКО для Telegram ID 6088705085
// Источник правды — бэкенд (admin_router.require_admin):
//   * заголовок X-Telegram-Id обязателен, иначе 403;
//   * тот же ID обязан совпасть с user_id из ПОДПИСАННОГО initData
//     (HMAC-SHA256) — иначе 403, поэтому одного заголовка мало;
//   * выдача Stars — атомарно (bonus_stars, одна транзакция).
// Здесь только UX-гейт: кнопка в профиле + модалка с 3 вкладками.
// ==========================================================

const ADMIN_TELEGRAM_ID = 6088705085;
const ADMIN_API_BASE = '/api/admin';

/** Telegram ID текущего пользователя (null — вне Telegram/демо-режим). */
function getTelegramUserId() {
    try {
        const tg = window.Telegram && window.Telegram.WebApp;
        const id = tg && tg.initDataUnsafe && tg.initDataUnsafe.user && tg.initDataUnsafe.user.id;
        const numeric = Number(id);
        return Number.isFinite(numeric) && numeric > 0 ? numeric : null;
    } catch (e) {
        return null;
    }
}

/** true, если открыт аккаунт администратора (UX-гейт, НЕ защита). */
function isAdminUser() {
    return getTelegramUserId() === ADMIN_TELEGRAM_ID;
}

/** Уведомление админки (устойчиво к отсутствию хелперов тостов). */
function adminNotify(text) {
    try {
        if (typeof showStreakToast === 'function') { showStreakToast(text); return; }
    } catch (e) { /* ignore */ }
    try {
        if (typeof showToast === 'function') { showToast(text); return; }
    } catch (e) { /* ignore */ }
    console.log('[ADMIN]', text);
}

/** Тактильный отклик Telegram для админки — общий хелпер triggerHaptic(). */
function adminHaptic(style) {
    triggerHaptic(style || 'light');
}

/** Показывает кнопку «👑 Admin Panel» в профиле только админу. */
function initAdminPanel() {
    const button = document.getElementById('admin-menu-item');
    if (!button) return;
    if (!isAdminUser()) {
        button.style.display = 'none';
        return;
    }
    button.style.display = '';
}

/**
 * fetch для /api/admin/*: добавляет обязательный X-Telegram-Id и initData.
 * Ошибки FastAPI ({detail} / {message}) превращает в Error с понятным текстом.
 */
async function adminFetch(path, options) {
    const opts = Object.assign({}, options || {});
    const uid = getTelegramUserId();
    const extra = Object.assign({
        'X-Telegram-Id': uid === null ? '' : String(uid),
    }, (options && options.headers) || {});
    opts.headers = apiHeaders(extra);

    let response;
    try {
        response = await fetch(ADMIN_API_BASE + path, opts);
    } catch (e) {
        throw new Error('Сервер недоступен. Проверьте соединение.');
    }

    let data = null;
    try { data = await response.json(); } catch (e) { data = null; }

    if (!response.ok) {
        let message = 'HTTP ' + response.status;
        if (data) {
            const raw = data.detail || data.message;
            if (typeof raw === 'string' && raw) message = raw;
            else if (Array.isArray(raw) && raw.length) {
                message = raw.map(function (d) { return (d && d.msg) ? d.msg : ''; }).join('; ') || message;
            }
        }
        throw new Error(message);
    }
    return data || {};
}

/** Открывает модалку админки (только для админа). */
function openAdminModal() {
    if (!isAdminUser()) {
        adminNotify('Доступ только для администратора');
        return;
    }
    const modal = document.getElementById('admin-modal');
    if (!modal) return;
    modal.style.display = 'flex';
    adminHaptic('light');
    switchAdminTab('stats');
}

/** Закрывает модалку админки. */
function closeAdminModal() {
    const modal = document.getElementById('admin-modal');
    if (modal) modal.style.display = 'none';
}

/** Переключение вкладок: 📊 статистика / 🎰 шансы / 👤 выдача Stars. */
function switchAdminTab(tabName) {
    const tabs = ['stats', 'chances', 'users', 'grant'];
    tabs.forEach(function (name) {
        const button = document.getElementById('admin-tab-btn-' + name);
        const panel = document.getElementById('admin-tab-' + name);
        const active = name === tabName;
        if (button) button.classList.toggle('active', active);
        if (panel) panel.classList.toggle('active', active);
    });
    if (tabName === 'chances') loadAdminChances();
    if (tabName === 'stats') loadAdminStats();
    if (tabName === 'users') loadAdminUsers(adminUsersQuery(), 1);
}

/** Подпись под блоком: обычная / ошибка / успех. */
function adminSetHint(elementId, text, kind) {
    const el = document.getElementById(elementId);
    if (!el) return;
    el.innerText = text || '';
    el.classList.remove('is-error', 'is-success');
    if (kind === 'error') el.classList.add('is-error');
    if (kind === 'success') el.classList.add('is-success');
}

/** GET /api/admin/stats -> 3 карточки. */
async function loadAdminStats() {
    const usersEl = document.getElementById('admin-stat-users');
    const starsEl = document.getElementById('admin-stat-stars');
    const activeEl = document.getElementById('admin-stat-active');
    if (usersEl) usersEl.innerText = '…';
    if (starsEl) starsEl.innerText = '…';
    if (activeEl) activeEl.innerText = '…';

    try {
        const data = await adminFetch('/stats');
        if (usersEl) usersEl.innerText = formatStars(data.total_users);
        if (starsEl) starsEl.innerText = formatStars(data.total_stars_in_economy);
        if (activeEl) activeEl.innerText = formatStars(data.active_24h);
    } catch (e) {
        if (usersEl) usersEl.innerText = '—';
        if (starsEl) starsEl.innerText = '—';
        if (activeEl) activeEl.innerText = '—';
        adminNotify('Админка: ' + e.message);
    }
}

/** GET /api/admin/chances -> список лута с весами. */
async function loadAdminChances() {
    const list = document.getElementById('admin-chances-list');
    if (list) list.innerHTML = '<div class="admin-hint">Загрузка…</div>';
    try {
        const data = await adminFetch('/chances');
        renderAdminChances(data.items || []);
    } catch (e) {
        if (list) list.innerHTML = '<div class="admin-hint is-error">' + escapeHtml(e.message) + '</div>';
    }
}

/** Отрисовка лута: название, текущий % и инпут веса + кнопка сохранения. */
function renderAdminChances(items) {
    const list = document.getElementById('admin-chances-list');
    if (!list) return;
    if (!items.length) {
        list.innerHTML = '<div class="admin-hint">Список пуст: предметы сидируются при старте бэкенда.</div>';
        return;
    }
    list.innerHTML = items.map(function (item) {
        const name = escapeHtml(item.name || item.item_key || '—');
        const key = escapeHtml(item.item_key || '');
        const percent = Number(item.chance_percent) || 0;
        const weight = Number(item.drop_weight) || 0;
        const rowClass = item.is_active ? 'admin-chance-row' : 'admin-chance-row is-disabled';
        return '<div class="' + rowClass + '">' +
            '<div class="admin-chance-name">' +
            '<span class="admin-chance-title">' + name + '</span>' +
            '<span class="admin-chance-percent">' + percent.toFixed(2) + '% • ' + key + '</span>' +
            '</div>' +
            '<input class="admin-input admin-weight-input" id="admin-weight-' + item.id + '"' +
            ' type="number" min="0" step="1" value="' + weight + '">' +
            '<button class="admin-btn admin-save-btn" onclick="saveAdminChance(' + item.id + ')">💾</button>' +
            '</div>';
    }).join('');
}

/** POST /api/admin/update-chance — сохранить вес (применяется сразу). */
async function saveAdminChance(itemId) {
    const input = document.getElementById('admin-weight-' + itemId);
    if (!input) return;
    const weight = Number(input.value);
    if (!Number.isFinite(weight) || weight < 0) {
        adminNotify('Вес должен быть числом ≥ 0');
        return;
    }
    try {
        const data = await adminFetch('/update-chance', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ item_id: itemId, new_weight: weight }),
        });
        renderAdminChances(data.items || []);
        adminHaptic('medium');
        adminNotify('Вес сохранён: ' + weight);
    } catch (e) {
        adminNotify('Ошибка: ' + e.message);
    }
}

// --- Вкладка «👥 Игроки»: поиск с debounce + пагинация + быстрая выдача ---

const ADMIN_USERS_LIMIT = 30;         // размер страницы (как DEFAULT_USERS_LIMIT)
const ADMIN_USERS_DEBOUNCE_MS = 350;  // задержка поиска при вводе (300-400 мс)

let adminUsersPage = 1;               // текущая страница (1-based)
let adminUsersTotal = 0;              // всего найдено по текущему фильтру
let adminUsersTimer = null;           // таймер debounce ввода

/** Значение поискового поля (устойчиво к отсутствию элемента). */
function adminUsersQuery() {
    const el = document.getElementById('user-search-input');
    return el ? String(el.value || '').trim() : '';
}

/** Отрисовка строк таблицы игроков + кнопка «🎁 Выдать». */
function renderAdminUsers(users) {
    const body = document.getElementById('admin-users-body');
    if (!body) return;
    if (!users.length) {
        body.innerHTML = '<tr><td class="admin-users-empty" colspan="4">Ничего не найдено</td></tr>';
        return;
    }
    body.innerHTML = users.map(function (user) {
        const uid = Number(user.telegram_id) || 0;
        const username = user.username ? '@' + escapeHtml(user.username) : '—';
        // Баланс (Stars + Bonus) — ровно то, что игрок может потратить.
        const total = (Number(user.balance) || 0) + (Number(user.bonus_stars) || 0);
        return '<tr class="admin-user-row">' +
            '<td class="admin-user-id">' + uid + '</td>' +
            '<td class="admin-user-name">' + username + '</td>' +
            '<td class="admin-user-balance">' + formatStars(total) + '</td>' +
            '<td><button class="admin-btn admin-grant-row-btn" onclick="adminGrantToUser(' + uid + ')">🎁 Выдать</button></td>' +
            '</tr>';
    }).join('');
}

/** Счётчик страниц + блокировка кнопок на границах диапазона. */
function renderAdminUsersPager() {
    const pages = Math.max(1, Math.ceil(adminUsersTotal / ADMIN_USERS_LIMIT));
    const pageEl = document.getElementById('admin-users-page');
    const prev = document.getElementById('admin-users-prev');
    const next = document.getElementById('admin-users-next');
    if (pageEl) pageEl.innerText = adminUsersPage + ' / ' + pages;
    if (prev) prev.disabled = adminUsersPage <= 1;
    if (next) next.disabled = adminUsersPage >= pages;
    adminSetHint(
        'admin-users-hint',
        adminUsersTotal ? ('Найдено: ' + formatStars(adminUsersTotal)) : 'Ничего не найдено',
        ''
    );
}

/**
 * GET /api/admin/users?page&limit&search -> таблица игроков.
 * searchQuery не передан -> берётся текущее значение поля поиска.
 * page не передан -> первая страница.
 */
async function loadAdminUsers(searchQuery, page) {
    const search = (typeof searchQuery === 'string') ? searchQuery.trim() : adminUsersQuery();
    const requested = Number(page);
    const targetPage = (Number.isFinite(requested) && requested >= 1) ? Math.floor(requested) : 1;

    const body = document.getElementById('admin-users-body');
    if (body) body.innerHTML = '<tr><td class="admin-users-empty" colspan="4">Загрузка…</td></tr>';
    adminSetHint('admin-users-hint', 'Загрузка…', '');

    try {
        const path = '/users?page=' + targetPage + '&limit=' + ADMIN_USERS_LIMIT +
            (search ? '&search=' + encodeURIComponent(search) : '');
        const data = await adminFetch(path);
        // Страницу берём из ответа сервера (он же ограничивает limit).
        adminUsersPage = Number(data.page) || targetPage;
        adminUsersTotal = Number(data.total) || 0;
        renderAdminUsers(Array.isArray(data.users) ? data.users : []);
        renderAdminUsersPager();
    } catch (e) {
        if (body) {
            body.innerHTML = '<tr><td class="admin-users-empty is-error" colspan="4">' +
                escapeHtml(e.message) + '</td></tr>';
        }
        adminSetHint('admin-users-hint', 'Ошибка: ' + e.message, 'error');
    }
}

/** Debounce ввода: пока админ печатает, запросы не уходят (350 мс). */
function onAdminUserSearchInput() {
    if (adminUsersTimer) clearTimeout(adminUsersTimer);
    adminUsersTimer = setTimeout(function () {
        adminUsersTimer = null;
        loadAdminUsers(adminUsersQuery(), 1);  // новый поиск -> всегда 1-я страница
    }, ADMIN_USERS_DEBOUNCE_MS);
}

/** Пагинация «◀ Назад» / «Вперёд ▶». */
function adminUsersPrev() { loadAdminUsers(adminUsersQuery(), adminUsersPage - 1); }
function adminUsersNext() { loadAdminUsers(adminUsersQuery(), adminUsersPage + 1); }

/** «🎁 Выдать»: подставляет Telegram ID в форму выдачи и открывает её вкладку. */
function adminGrantToUser(telegramId) {
    const uid = Number(telegramId);
    if (!Number.isFinite(uid) || uid <= 0) {
        adminNotify('Некорректный Telegram ID игрока');
        return;
    }
    const input = document.getElementById('admin-grant-user');
    if (input) input.value = String(uid);
    switchAdminTab('grant');
    adminSetHint('admin-grant-result', 'Игрок ' + uid + ' выбран — укажите сумму ⭐', '');
    const amountEl = document.getElementById('admin-grant-amount');
    if (amountEl && typeof amountEl.focus === 'function') amountEl.focus();
    adminHaptic('light');
}

/** POST /api/admin/grant-stars — атомарная выдача Stars игроку. */
async function adminGrantStars() {
    const userEl = document.getElementById('admin-grant-user');
    const amountEl = document.getElementById('admin-grant-amount');
    const reasonEl = document.getElementById('admin-grant-reason');
    const button = document.getElementById('admin-grant-btn');

    const targetUserId = Number(userEl && userEl.value);
    const amount = Number(amountEl && amountEl.value);
    const reason = ((reasonEl && reasonEl.value) || '').trim();

    if (!Number.isFinite(targetUserId) || targetUserId <= 0) {
        adminSetHint('admin-grant-result', 'Укажите корректный Telegram ID игрока', 'error');
        return;
    }
    if (!Number.isFinite(amount) || amount <= 0) {
        adminSetHint('admin-grant-result', 'Сумма должна быть больше 0', 'error');
        return;
    }

    if (button) button.disabled = true;
    adminSetHint('admin-grant-result', 'Отправка…', '');

    try {
        const data = await adminFetch('/grant-stars', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ target_user_id: targetUserId, amount: amount, reason: reason }),
        });
        adminSetHint(
            'admin-grant-result',
            '✅ ' + (data.message || 'Начислено') + '. Баланс игрока: ' + formatStars(data.new_balance) + ' ⭐',
            'success'
        );
        if (amountEl) amountEl.value = '';
        adminHaptic('medium');
        loadAdminStats();
    } catch (e) {
        adminSetHint('admin-grant-result', '❌ ' + e.message, 'error');
    } finally {
        if (button) button.disabled = false;
    }
}

// --- Экспорт в window: inline-обработчики index.html ищут функции глобально ---
window.initAdminPanel = initAdminPanel;
window.isAdminUser = isAdminUser;
window.openAdminModal = openAdminModal;
window.closeAdminModal = closeAdminModal;
window.switchAdminTab = switchAdminTab;
window.loadAdminStats = loadAdminStats;
window.loadAdminChances = loadAdminChances;
window.saveAdminChance = saveAdminChance;
window.adminGrantStars = adminGrantStars;
window.loadAdminUsers = loadAdminUsers;
window.onAdminUserSearchInput = onAdminUserSearchInput;
window.adminUsersPrev = adminUsersPrev;
window.adminUsersNext = adminUsersNext;
window.adminGrantToUser = adminGrantToUser;

// Показываем кнопку «👑 Admin Panel» сразу при старте (если это админ).
if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', initAdminPanel);
} else {
    initAdminPanel();
}

// ==========================================================
// 🎁 ПОДАРОЧНЫЕ КОРОБКИ (Mines 5x5)
// Источник правды — бэкенд (main.py):
//   GET  /api/mines/state   — активная игра (восстановление после перезагрузки);
//   POST /api/mines/start   — ставка + новая секретная сетка 5x5;
//   POST /api/mines/step    — открыть коробку { game_id, cell_index };
//   POST /api/mines/cashout — забрать выигрыш (ставка * current_multiplier).
// Клиент НЕ решает, где мина: сетка генерируется и живёт на сервере, поэтому
// подмена ответа в DevTools не даёт знания о поле.
// ==========================================================

const MINES_CELLS = 25;             // поле 5x5
const MINES_COUNTS = [3, 5, 10];    // допустимые количества мин

let minesCells = [];                // DOM-ссылки на 25 ячеек
let minesGridBuilt = false;         // сетка строится один раз
let minesActiveGame = null;         // активная игра (JSON сервера) или null
let minesRevealedCells = new Set(); // открытые индексы (быстрые проверки/анимация)
let minesSelectedMines = 3;         // выбранное число мин (3 / 5 / 10)
let minesBusy = false;              // защита от двойных тапов

// Множитель в UI: «1.12x» — сервер отдаёт уже округлённое значение.
function formatMinesMultiplier(value) {
    const multiplier = Number(value);
    return (isFinite(multiplier) && multiplier > 0 ? multiplier : 1).toFixed(2) + 'x';
}

// Целые Stars в UI (никаких «112.000000001»).
function formatMinesStars(value) {
    const amount = Number(value);
    return (isFinite(amount) ? Math.max(0, Math.round(amount)) : 0) + ' ⭐';
}

// Мощный «error»-отклик для мины: notificationOccurred('error').
// Поддерживаем оба написания Telegram API (HapticFeedback — канон, Haptics —
// встречается в части клиентов/обёртках), чтобы вибрация не терялась.
function minesHapticError() {
    try {
        const tg = window.Telegram && window.Telegram.WebApp;
        const haptic = (tg && (tg.HapticFeedback || tg.Haptics)) || null;
        if (haptic && typeof haptic.notificationOccurred === 'function') {
            haptic.notificationOccurred('error');
            return;
        }
    } catch (e) { /* HapticFeedback недоступен */ }
    if (typeof streakHaptic === 'function') streakHaptic('error');
}

function setMinesHint(text) {
    const hint = document.getElementById('mines-hint');
    if (hint) hint.innerText = text;
}

// Баланс из ответа сервера — мгновенно, без ре-запроса /api/user.
function applyMinesBalance(balance) {
    if (typeof balance !== 'number' || !isFinite(balance)) return;
    currentStars = normalizeStars(balance);
    localStorage.setItem('onyx_stars', String(currentStars));
    if (typeof updateStarsDisplay === 'function') updateStarsDisplay();
}

// Строим 25 коробок один раз: каждая — 3D-flip карточка (закрытая/открытая).
function buildMinesGrid() {
    const grid = document.getElementById('mines-grid');
    if (!grid || minesGridBuilt) return;
    grid.innerHTML = '';
    minesCells = [];
    for (let index = 0; index < MINES_CELLS; index++) {
        const cell = document.createElement('button');
        cell.type = 'button';
        cell.className = 'mines-cell';
        cell.dataset.index = String(index);
        cell.setAttribute('aria-label', 'Коробка ' + (index + 1));
        cell.innerHTML =
            '<span class="mines-cell-inner">' +
                '<span class="mines-face mines-face-front"><span class="mines-box-mark">🎁</span></span>' +
                '<span class="mines-face mines-face-back"></span>' +
            '</span>';
        cell.addEventListener('click', function () { minesRevealCell(index); });
        // Пока раунд не начат — карточки заблокированы (disabled).
        cell.disabled = true;
        grid.appendChild(cell);
        minesCells.push(cell);
    }
    minesGridBuilt = true;
}

// Блокировка поля: карточки кликабельны только во время активного раунда.
function setMinesCellsInteractive(enabled) {
    minesCells.forEach(function (cell) { cell.disabled = !enabled; });
}

// Всплывающий множитель над открытой коробкой (живёт ~0.9 с, затем удаляется).
function spawnMinesFloatMultiplier(index, multiplier) {
    const cell = minesCells[index];
    if (!cell) return;
    const float = document.createElement('span');
    float.className = 'mines-float-multiplier';
    float.textContent = formatMinesMultiplier(multiplier);
    cell.appendChild(float);
    setTimeout(function () { if (float.parentNode) float.parentNode.removeChild(float); }, 900);
}

// Переворот коробки: instant=true — без анимации (восстановление игры).
function flipMinesCell(index, kind, emoji, instant) {
    const cell = minesCells[index];
    if (!cell) return;
    const back = cell.querySelector('.mines-face-back');
    if (back) back.textContent = emoji || '';
    cell.classList.remove('revealed-gift', 'revealed-mine');
    cell.classList.add(kind === 'mine' ? 'revealed-mine' : 'revealed-gift');
    if (instant) {
        cell.classList.add('mines-no-anim');
        cell.classList.add('flipped');
        setTimeout(function () { cell.classList.remove('mines-no-anim'); }, 60);
    } else {
        cell.classList.add('flipped');
    }
}

// Сброс поля к «все коробки закрыты» (перед новым раундом / при загрузке).
function resetMinesBoard(instant) {
    const grid = document.getElementById('mines-grid');
    if (grid) {
        grid.classList.remove('mines-lost');
        if (instant) {
            grid.classList.add('mines-instant');
            setTimeout(function () { grid.classList.remove('mines-instant'); }, 60);
        }
    }
    minesRevealedCells = new Set();
    minesCells.forEach(function (cell) {
        cell.classList.remove('flipped', 'revealed-gift', 'revealed-mine');
        const back = cell.querySelector('.mines-face-back');
        if (back) back.textContent = '';
    });
    setMinesCellsInteractive(false);
}

// После проигрыша показываем ВСЕ остальные мины (по full_grid с сервера).
function showMinesFullGrid(fullGrid) {
    if (!Array.isArray(fullGrid)) return;
    fullGrid.forEach(function (value, index) {
        if (minesRevealedCells.has(index)) return;   // найденные подарки не трогаем
        if (Number(value) === 1) {
            flipMinesCell(index, 'mine', '💥');
        } else {
            flipMinesCell(index, 'gift', '⭐');
        }
    });
}

// Множитель + сумма выигрыша; если игра активна — сумма дублируется на кнопке.
// maxWin — ПОТОЛОК выплаты раунда (см. mines_roll_tier на бэенде): реальный
// максимум может быть ниже множителя, поэтому показываем его честно.
function updateMinesStats(multiplier, winAmount, maxWin) {
    const multEl = document.getElementById('mines-multiplier');
    const winEl = document.getElementById('mines-win');
    if (multEl) multEl.innerText = formatMinesMultiplier(multiplier);
    if (winEl) winEl.innerText = formatMinesStars(winAmount);
    const actionBtn = document.getElementById('mines-action-btn');
    if (actionBtn && actionBtn.classList.contains('mines-cashout')) {
        actionBtn.innerText = 'ЗАБРАТЬ ' + Math.max(0, Math.round(Number(winAmount) || 0)) + ' STARS';
    }
    // Подсказка подсказывает реальную «крышку» раунда, а не только множитель.
    const cap = Number(maxWin);
    if (isFinite(cap) && cap > 0) {
        setMinesHint('Максимум этого раунда: ' + formatMinesStars(cap)
            + ' ⭐. Больше не выиграть.');
    }
}

// Главная кнопка: 'idle' — «ИГРАТЬ» (фиолетовая), 'active' — «ЗАБРАТЬ X STARS»
// (крупная зелёная). Забирать можно только после первой открытой коробки,
// поэтому до неё кнопка заблокирована с подсказкой.
function setMinesActionState(state, winAmount, canCashout) {
    const btn = document.getElementById('mines-action-btn');
    if (!btn) return;
    if (state === 'active') {
        const canCash = canCashout !== false;
        btn.classList.toggle('mines-cashout', canCash);
        btn.classList.toggle('mines-start', !canCash);
        btn.disabled = !canCash;
        btn.innerText = canCash
            ? 'ЗАБРАТЬ ' + Math.max(0, Math.round(Number(winAmount) || 0)) + ' STARS'
            : 'ОТКРОЙ КОРОБКУ';
    } else {
        btn.classList.remove('mines-cashout');
        btn.classList.add('mines-start');
        btn.disabled = false;
        btn.innerText = 'ИГРАТЬ';
    }
}

// Во время активной игры ставку и количество мин менять нельзя.
function setMinesControlsDisabled(disabled) {
    const input = document.getElementById('mines-bet-input');
    if (input) input.disabled = !!disabled;
    MINES_COUNTS.forEach(function (option) {
        const btn = document.getElementById('mines-btn-' + option);
        if (btn) btn.disabled = !!disabled;
    });
}

// Подсветка выбранного количества мин (3 / 5 / 10).
function highlightMinesCount(value) {
    MINES_COUNTS.forEach(function (option) {
        const btn = document.getElementById('mines-btn-' + option);
        if (btn) btn.classList.toggle('active', option === Number(value));
    });
}

// Выбор количества мин — только ДО старта раунда.
function selectMinesCount(count) {
    const value = parseInt(count, 10);
    if (MINES_COUNTS.indexOf(value) === -1) return;
    if (minesActiveGame && minesActiveGame.status === 'active') return;
    triggerHaptic('light');
    minesSelectedMines = value;
    highlightMinesCount(value);
}

// Быстрая ставка: кнопки 10 / 50 / 100 проставляют значение в поле.
function minesSetBet(amount) {
    const input = document.getElementById('mines-bet-input');
    if (!input || input.disabled) return;
    triggerHaptic('light');
    input.value = String(Math.max(1, parseInt(amount, 10) || 1));
}

// Главная кнопка: игра активна -> «ЗАБРАТЬ», иначе -> «ИГРАТЬ».
function onMinesActionClick() {
    if (minesBusy) return;
    if (minesActiveGame && minesActiveGame.status === 'active') {
        cashoutMines();
    } else {
        startMinesGame();
    }
}

// Старт раунда: POST /api/mines/start (ставка списывается на сервере).
async function startMinesGame() {
    const input = document.getElementById('mines-bet-input');
    const bet = parseInt(input && input.value, 10);
    if (!isFinite(bet) || bet < 1) {
        if (typeof showStreakToast === 'function') showStreakToast('Введите ставку (от 1 ⭐)');
        return;
    }

    // Кнопка старта — средний тактильный отклик (как «Крутить» / «Поставить»).
    triggerHaptic('medium');
    minesBusy = true;
    const btn = document.getElementById('mines-action-btn');
    if (btn) btn.disabled = true;
    try {
        const data = await apiFetch('/api/mines/start', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ bet_amount: bet, mines_count: minesSelectedMines }),
        });
        if (!data || !data.game_id) return;

        minesActiveGame = data;
        minesSelectedMines = Number(data.mines_count) || minesSelectedMines;
        highlightMinesCount(minesSelectedMines);
        resetMinesBoard(true);
        // resumed: открываем уже найденные коробки без анимации.
        (data.revealed_cells || []).forEach(function (index) {
            flipMinesCell(index, 'gift', '⭐', true);
            minesRevealedCells.add(index);
        });
        setMinesCellsInteractive(true);
        applyMinesBalance(data.new_balance != null ? data.new_balance : data.balance);
        updateMinesStats(data.current_multiplier, data.win_amount, data.max_win);
        setMinesActionState('active', data.win_amount, minesRevealedCells.size > 0);
        setMinesControlsDisabled(true);
        setMinesHint('Открывай коробки — множитель растёт. Попадёшь на мину — ставка сгорает.');
        if (data.resumed && typeof showStreakToast === 'function') {
            showStreakToast('Продолжаем незавершённую игру 🎁');
        }
    } catch (e) {
        // 400 (недостаточно Stars / некорректная ставка) — серверный текст.
        if (typeof showStreakToast === 'function') {
            showStreakToast((e && e.message) ? e.message : 'Не удалось начать игру');
        }
        loadMinesState();
    } finally {
        minesBusy = false;
        if (btn) btn.disabled = false;
    }
}

// Восстановление активной игры (перезагрузка Mini App, вход на экран).
async function loadMinesState() {
    try {
        const data = await apiFetch('/api/mines/state', { method: 'GET' });
        if (!data) return;
        if (data.active && data.game_id) {
            minesActiveGame = data;
            minesSelectedMines = Number(data.mines_count) || minesSelectedMines;
            highlightMinesCount(minesSelectedMines);
            resetMinesBoard(true);
            (data.revealed_cells || []).forEach(function (index) {
                flipMinesCell(index, 'gift', '⭐', true);
                minesRevealedCells.add(index);
            });
            setMinesCellsInteractive(true);
            applyMinesBalance(data.new_balance != null ? data.new_balance : data.balance);
            updateMinesStats(data.current_multiplier, data.win_amount, data.max_win);
            setMinesActionState('active', data.win_amount, minesRevealedCells.size > 0);
            setMinesControlsDisabled(true);
        } else {
            minesActiveGame = null;
            setMinesCellsInteractive(false);
            setMinesActionState('idle');
            setMinesControlsDisabled(false);
            applyMinesBalance(data.new_balance != null ? data.new_balance : data.balance);
        }
    } catch (e) {
        console.warn('[MINES] state недоступен:', e);
    }
}

// Открытие коробки: POST /api/mines/step (где мина — решает только сервер).
async function minesRevealCell(index) {
    if (minesBusy) return;
    if (!minesActiveGame || minesActiveGame.status !== 'active') return;
    if (minesRevealedCells.has(index)) return;   // уже открыта

    minesBusy = true;
    try {
        const data = await apiFetch('/api/mines/step', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ game_id: minesActiveGame.game_id, cell_index: index }),
        });
        if (!data) return;

        if (data.is_mine) {
            // МИНА: мощный Haptic (error), тёмно-красное поле, открыты ВСЕ карточки.
            minesHapticError();
            flipMinesCell(index, 'mine', '💥');
            showMinesFullGrid(data.full_grid);
            const grid = document.getElementById('mines-grid');
            if (grid) grid.classList.add('mines-lost');
            minesActiveGame = null;
            setMinesCellsInteractive(false);
            applyMinesBalance(data.new_balance != null ? data.new_balance : data.balance);
            updateMinesStats(0, 0);
            setMinesActionState('idle');
            setMinesControlsDisabled(false);
            setMinesHint('💥 Мина! Ставка сгорела — попробуй ещё раз.');
            if (typeof showStreakToast === 'function') showStreakToast('💥 Мина! Ставка сгорела.');
            return;
        }

        // ПОДАРОК: лёгкий Haptic, зелёная подсветка, всплывающий множитель.
        triggerHaptic('light');
        flipMinesCell(index, 'gift', '⭐');
        minesRevealedCells.add(index);
        applyMinesBalance(data.new_balance != null ? data.new_balance : data.balance);

        if (data.status === 'won') {
            // Открыты ВСЕ подарки — сервер сам выплатил максимум (auto_cashout).
            handleMinesWin(data, true);
            return;
        }

        spawnMinesFloatMultiplier(index, data.current_multiplier);
        minesActiveGame = Object.assign({}, minesActiveGame, {
            status: 'active',
            current_multiplier: data.current_multiplier,
            win_amount: data.win_amount,
            revealed_cells: data.revealed_cells || [],
        });
        updateMinesStats(data.current_multiplier, data.win_amount, data.max_win);
        setMinesActionState('active', data.win_amount, true);
    } catch (e) {
        // 400 (ячейка уже открыта / игра завершена) — серверный текст + ресинк.
        if (typeof showStreakToast === 'function') {
            showStreakToast((e && e.message) ? e.message : 'Не удалось открыть коробку');
        }
        loadMinesState();
    } finally {
        minesBusy = false;
    }
}

// Победа (cashout или полный очист поля): Haptic success, тост, сброс кнопки.
function handleMinesWin(data, revealMines) {
    if (!data) return;
    triggerHaptic('success');
    applyMinesBalance(data.new_balance != null ? data.new_balance : data.balance);
    updateMinesStats(data.current_multiplier, data.win_amount, data.max_win);
    if (revealMines) {
        // Игра завершена — показываем, где стояли мины (секрет уже раскрыт).
        (data.full_grid || []).forEach(function (value, index) {
            if (Number(value) === 1 && !minesRevealedCells.has(index)) {
                flipMinesCell(index, 'mine', '💥');
            }
        });
    }
    minesActiveGame = null;
    setMinesCellsInteractive(false);
    setMinesControlsDisabled(false);
    setMinesActionState('idle');
    const won = Math.max(0, Math.round(Number(data.win_amount) || 0));
    setMinesHint('🎉 Выигрыш ' + won + ' ⭐ зачислен на баланс!');
    if (typeof showStreakToast === 'function') {
        showStreakToast('🎉 Выигрыш ' + won + ' ⭐ зачислен!');
    }
}

// Забрать выигрыш: POST /api/mines/cashout (int(ставка * current_multiplier)).
async function cashoutMines() {
    if (!minesActiveGame || minesBusy) return;
    // Сервер требует хотя бы одну открытую коробку — не мучаем его запросом.
    if (minesRevealedCells.size === 0) return;
    triggerHaptic('medium');
    minesBusy = true;
    const btn = document.getElementById('mines-action-btn');
    if (btn) btn.disabled = true;
    try {
        const data = await apiFetch('/api/mines/cashout', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ game_id: minesActiveGame.game_id }),
        });
        handleMinesWin(data, true);
    } catch (e) {
        if (typeof showStreakToast === 'function') {
            showStreakToast((e && e.message) ? e.message : 'Не удалось забрать выигрыш');
        }
        loadMinesState();
    } finally {
        minesBusy = false;
        if (btn) btn.disabled = false;
    }
}

// Старт режима: строим поле и восстанавливаем активную игру с сервера.
function initMines() {
    buildMinesGrid();
    resetMinesBoard(true);
    setMinesActionState('idle');
    highlightMinesCount(minesSelectedMines);
    loadMinesState();
}

// --- Экспорт в window (inline-обработчики onclick из index.html) ---
window.onMinesActionClick = onMinesActionClick;
window.selectMinesCount = selectMinesCount;
window.minesSetBet = minesSetBet;
window.minesRevealCell = minesRevealCell;
window.loadMinesState = loadMinesState;
window.initMines = initMines;

if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', initMines);
} else {
    initMines();
}

// ==========================================================================
// 🚀 CRYPTO ROCKET (Crash) — мультиплеерный режим «Ракета»
// Источник правды — бэкенд (main.py, раздел 4f):
//   GET  /api/rocket/stream — SSE: кадр комнаты ВСЕМ клиентам каждые 50 мс;
//   POST /api/rocket/bet    — ставка в фазе waiting (списание Stars);
//   POST /api/rocket/cashout— зафиксировать выигрыш int(ставка * икс).
// Крашпоинт приходит ТОЛЬКО после взрыва, авто-забор считает сервер —
// поэтому ни подсмотреть секрет раунда, ни «дорисовать» выигрыш нельзя.
// ==========================================================================

const RK_HISTORY_CHIPS = 10;      // сколько иксов в ленте истории
const RK_TIME_WINDOW = 9;         // окно графика по времени полёта, сек
const RK_Y_MAX = 3.5;              // верхняя граница оси икса (потолок краша)
const RK_FEED_MS = 2600;          // сколько «висит» плашка кэшаута на Canvas
const RK_COINS = 22;              // монет в салюте при заборе
const RK_BET_KEY = 'onyx_rk_bet';

// --- состояние UI-стороны -------------------------------------------------
let rkState = null;               // последний кадр комнаты с сервера
let rkOpen = false;               // открыт ли сейчас экран «Ракета»
let rkStream = null;              // EventSource
let rkRetry = 0;                  // счётчик переподключений SSE
let rkRetryTimer = 0;             // таймер переподключения
let rkPrevStatus = '';            // предыдущая фаза (детект переходов)
let rkPrevRound = -1;             // номер предыдущего раунда
let rkPrevMult = 1;               // предыдущий икс (для пульсации)
let rkWholeTick = 1;              // последний пройденный ЦЕЛЫЙ икс (гаптик)
let rkBetBusy = false;            // защита от двойного тапа «СДЕЛАТЬ СТАВКУ»
let rkCashBusy = false;           // защита от двойного тапа «ЗАБРАТЬ»
let rkCurve = [];                 // точки траектории [{t, m}]
let rkTrail = [];                 // искры шлейфа [{x, y, vx, vy, life, r}]
let rkPops = [];                  // всплывающие плашки кэшаутов на Canvas
let rkSeenFeed = new Set();       // id уже показанных кэшаутов раунда
let rkCrashAt = 0;                // performance.now() момента взрыва
let rkRaf = null;                 // requestAnimationFrame кадра
let rkLastFrame = 0;              // время предыдущего кадра (для dt)
let rkCanvas = null;
let rkCtx = null;
let rkBox = { w: 0, h: 0, dpr: 1 };
let rkTip = { x: 40, y: 0, a: -0.8 };   // «голова» ракеты: точка и угол
let rkListSig = '';               // подпись таблицы ставок (перерисовка по факту)
let rkHistSig = '';               // подпись ленты истории

/** Telegram id текущего игрока (из initData на клиенте). */
function rkMyId() {
    const tg = window.Telegram && window.Telegram.WebApp;
    const user = tg && tg.initDataUnsafe && tg.initDataUnsafe.user;
    return String((user && user.id) || '');
}

/** Моя ставка в текущем раунде или null. */
function rkMyBet(state) {
    const me = rkMyId();
    return ((state && state.bets) || []).find(b => String(b.user_id) === me) || null;
}

/** Уведомление игроку (переиспользуем тост ежедневной серии). */
function rkToast(text) {
    if (typeof showStreakToast === 'function') showStreakToast(text);
}

/** Вибрация 'error': в Telegram API есть и HapticFeedback, и Haptics. */
function rkHapticError() {
    const tg = window.Telegram && window.Telegram.WebApp;
    const haptic = (tg && (tg.HapticFeedback || tg.Haptics)) || null;
    if (haptic && typeof haptic.notificationOccurred === 'function') {
        haptic.notificationOccurred('error');
        return;
    }
    if (typeof streakHaptic === 'function') streakHaptic('error');
}

/** Обновляет баланс в шапке после списания/выплаты. */
function rkSetBalance(balance) {
    if (typeof balance !== 'number' || !isFinite(balance)) return;
    currentStars = normalizeStars(balance);
    try { localStorage.setItem('onyx_stars', String(currentStars)); } catch (e) { /* нет доступа */ }
    if (typeof updateStarsDisplay === 'function') updateStarsDisplay();
}

// ==========================================================================
// 1. Поток SSE: единственный источник правды, 20 кадров в секунду
// ==========================================================================

/** URL потока с initData в query: нативный EventSource не умеет заголовки. */
function rkStreamUrl() {
    const tg = window.Telegram && window.Telegram.WebApp;
    const raw = (tg && tg.initData) || '';
    return raw ? '/api/rocket/stream?init_data=' + encodeURIComponent(raw) : null;
}

function rkConnect() {
    if (rkStream || rkRetryTimer) return;
    const url = rkStreamUrl();
    if (!url) return;                 // вне Telegram поток авторизовать нечем
    let source;
    try {
        source = new EventSource(url);
    } catch (e) {
        rkScheduleReconnect();
        return;
    }
    rkStream = source;
    source.onopen = () => { rkRetry = 0; };
    source.onmessage = (event) => {
        rkRetry = 0;
        let frame;
        try { frame = JSON.parse(event.data); } catch (e) { return; }
        rkApply(frame);
    };
    source.onerror = () => {
        // Через прокси штатный авто-реконнект EventSource ненадёжен, поэтому
        // рвём соединение и поднимаем новое с нарастающей паузой.
        try { source.close(); } catch (e) { /* уже закрыт */ }
        rkStream = null;
        rkScheduleReconnect();
    };
}

function rkScheduleReconnect() {
    if (rkRetryTimer) return;
    const delay = Math.min(8000, 1000 * Math.pow(1.7, rkRetry++));
    rkRetryTimer = setTimeout(() => {
        rkRetryTimer = 0;
        if (rkOpen) rkConnect();
    }, delay);
}

function rkDisconnect() {
    if (rkRetryTimer) { clearTimeout(rkRetryTimer); rkRetryTimer = 0; }
    if (rkStream) {
        try { rkStream.close(); } catch (e) { /* уже закрыт */ }
        rkStream = null;
    }
}

/** Вызывается из navigateTo: поток и анимация живут только на экране «Ракета». */
function rkOnPageChange(pageId) {
    if (pageId === 'rocket') rkActivate(); else rkDeactivate();
}

function rkActivate() {
    if (rkOpen) return;
    rkOpen = true;
    rkConnect();
    rkStartCanvas();
}

function rkDeactivate() {
    if (!rkOpen) return;
    rkOpen = false;
    rkDisconnect();
    rkStopCanvas();
}

// ==========================================================================
// 2. Применение кадра: фазы, эффекты и перерисовка UI
// ==========================================================================

/** Главный вход: сюда приходит каждый кадр комнаты (20 раз в секунду). */
function rkApply(state) {
    if (!state || !state.status) return;
    const roundId = Number(state.round_id || 0);

    if (roundId !== rkPrevRound) {      // новый раунд — чистим визуальные хвосты
        rkPrevRound = roundId;
        rkCurve = [];
        rkTrail = [];
        rkPops = [];
        rkSeenFeed = new Set();
        rkPrevMult = 1;
        rkWholeTick = 1;                // гаптик по целым иксам — заново
        rkCrashAt = 0;
    }
    rkState = state;

    // Переходы фаз — здесь висят «сочные» эффекты (взрыв, тряска, вибрация).
    if (state.status !== rkPrevStatus) {
        if (state.status === 'flying') rkOnLift();
        else if (state.status === 'crashed') rkOnCrash(state);
        else rkOnIdle();
        rkPrevStatus = state.status;
    }

    if (state.status === 'flying') {
        rkPushPoint(Number(state.time_left || 0), Number(state.multiplier) || 1);
    }
    rkRenderMult(state);
    rkRenderHud(state);
    rkRenderHistory(state);
    rkRenderBets(state);
    rkRenderButton(state);
    rkRenderCard(state);
    rkSyncFeed(state);
}

/** Точка траектории: t — секунды полёта, m — икс (дубли отсекаем). */
function rkPushPoint(t, m) {
    if (!isFinite(t) || !isFinite(m)) return;
    const last = rkCurve[rkCurve.length - 1];
    if (last && Math.abs(last.t - t) < 0.015) return;
    rkCurve.push({ t: t, m: m });
    if (rkCurve.length > 600) rkCurve.splice(0, rkCurve.length - 600);
}

function rkOnLift() {
    rkTrail = [];
    rkPops = [];
    rkCrashAt = 0;
    triggerHaptic('light');
}

function rkOnIdle() {
    rkTrail = [];
    rkPops = [];
    rkCrashAt = 0;
}

/** Взрыв: тряска экрана + красная вспышка + вибрация 'error'. */
function rkOnCrash(state) {
    rkCrashAt = performance.now();
    const stage = document.getElementById('rocket-stage');
    if (stage) {
        stage.classList.remove('shake');
        void stage.offsetWidth;          // рестарт CSS-анимации через reflow
        stage.classList.add('shake');
        setTimeout(() => stage.classList.remove('shake'), 620);
    }
    const flash = document.getElementById('rocket-flash');
    if (flash) {
        flash.classList.remove('on');
        void flash.offsetWidth;
        flash.classList.add('on');
    }
    rkHapticError();
    const mine = rkMyBet(state);
    if (mine && !mine.cashed_out) {
        rkToast('💥 ПАДЕНИЕ на x' + Number(state.crash_point || 1).toFixed(2)
            + ' — ставка сгорела');
    }
}

// ==========================================================================
// 3. HUD: крупный счётчик икса, фаза, таймер
// ==========================================================================

function rkRenderMult(state) {
    const el = document.getElementById('rocket-mult');
    if (!el) return;
    const value = state.status === 'crashed' && state.crash_point != null
        ? Number(state.crash_point) : Number(state.multiplier) || 1;
    const text = value.toFixed(2) + 'x';

    if (el.textContent !== text) {
        el.textContent = text;
        if (value > rkPrevMult) {
            el.classList.remove('beat');
            void el.offsetWidth;
            el.classList.add('beat');   // пульс счётчика на шаге роста
            // Гаптик раз в ПРОЙДЕННЫЙ целый икс: на 20 кадрах/сек вибрировать
            // нельзя — телефон «гремит» непрерывно.
            const whole = Math.floor(value);
            if (whole > rkWholeTick) {
                rkWholeTick = whole;
                triggerHaptic('light');
            }
        }
    }
    rkPrevMult = value;

    const mine = rkMyBet(state);
    el.classList.toggle('dead', state.status === 'crashed');
    el.classList.toggle('won', !!mine && !!mine.cashed_out);
    el.classList.toggle('up', state.status === 'flying');
}

function rkRenderHud(state) {
    const phase = document.getElementById('rocket-phase');
    const sub = document.getElementById('rocket-sub');
    if (phase) {
        phase.textContent = state.status === 'waiting' ? 'СЛЕДУЮЩИЙ РАУНД'
            : (state.status === 'flying' ? 'ПОЛЁТ' : 'RUG PULL');
    }
    if (!sub) return;
    if (state.status === 'waiting') {
        const left = Math.max(0, Number(state.time_left) || 0);
        sub.textContent = 'ВЗЛЁТ ЧЕРЕЗ ' + left.toFixed(1) + 's';
        sub.classList.toggle('warn', left <= 2);
    } else if (state.status === 'flying') {
        sub.textContent = 'ВЫСОТА ' + Number(state.time_left || 0).toFixed(1) + 's';
        sub.classList.remove('warn');
    } else {
        sub.textContent = 'ПАДЕНИЕ НА x' + Number(state.crash_point || 1).toFixed(2);
        sub.classList.remove('warn');
    }
}

// ==========================================================================
// 4. Лента истории и live-таблица ставок
// ==========================================================================

/** Класс плашки истории: золото >=10x, изумруд >=2x, красный <1.5x. */
function rkChipClass(value) {
    const v = Number(value) || 0;
    if (v >= 10) return 'jack';
    if (v >= 2) return 'hot';
    if (v < 1.5) return 'cold';
    return '';
}

function rkRenderHistory(state) {
    const box = document.getElementById('rocket-history');
    if (!box) return;
    const values = (state.history || []).slice(-RK_HISTORY_CHIPS).reverse();
    const sig = values.join(',');
    if (sig === rkHistSig) return;   // перерисовка только при реальном изменении
    rkHistSig = sig;
    box.textContent = '';
    values.forEach(value => {
        const chip = document.createElement('span');
        chip.className = 'rocket-hist ' + rkChipClass(value);
        chip.textContent = Number(value).toFixed(2) + 'x';
        box.appendChild(chip);
    });
}

function rkRenderBets(state) {
    const list = document.getElementById('rocket-live-list');
    const counter = document.getElementById('rocket-live-count');
    if (!list) return;
    const bets = state.bets || [];
    if (counter) counter.textContent = String(bets.length);
    // 20 кадров в секунду не должны пересобирать DOM: подпись отсекает
    // перерисовку до реального изменения состава/статусов ставок.
    const sig = state.status + '|' + bets.map(b =>
        b.user_id + ':' + (b.cashed_out ? 'c' + b.win_multiplier : 'i')
        + ':' + b.bet_amount).join(';');
    if (sig === rkListSig) return;
    rkListSig = sig;

    list.textContent = '';
    if (!bets.length) {
        const empty = document.createElement('div');
        empty.className = 'rocket-live-empty';
        empty.textContent = state.status === 'waiting'
            ? 'Пока никто не поставил — будь первым!' : 'В этом раунде никто не рискнул';
        list.appendChild(empty);
        return;
    }

    const me = rkMyId();
    bets.forEach(bet => {
        const row = document.createElement('div');
        row.className = 'rocket-bet' + (String(bet.user_id) === me ? ' me' : '');

        const av = document.createElement('div');
        av.className = 'rocket-bet-av';
        if (bet.photo_url) {
            const img = document.createElement('img');
            img.src = bet.photo_url;
            img.alt = '';
            img.onerror = () => { av.textContent = '👤'; };
            av.appendChild(img);
        } else {
            av.textContent = String(bet.user_id) === me ? '😎' : '👤';
        }

        const name = document.createElement('div');
        name.className = 'rocket-bet-name';
        name.textContent = (bet.username || ('user' + bet.user_id))
            + (String(bet.user_id) === me ? ' (вы)' : '');

        const sum = document.createElement('div');
        sum.className = 'rocket-bet-sum';
        sum.textContent = formatStars(bet.bet_amount) + ' ⭐';

        const tag = document.createElement('div');
        if (bet.cashed_out) {
            tag.className = 'rocket-bet-tag won';
            tag.textContent = '+' + formatStars(bet.win_amount);
        } else if (state.status === 'crashed') {
            tag.className = 'rocket-bet-tag lost';
            tag.textContent = 'СГОРЕЛ';
        } else {
            tag.textContent = 'В ИГРЕ';
        }

        row.appendChild(av);
        row.appendChild(name);
        row.appendChild(sum);
        row.appendChild(tag);
        list.appendChild(row);
    });
}

/** Подпись карточки режима на главном экране. */
function rkRenderCard(state) {
    const sub = document.getElementById('rocket-card-sub');
    if (!sub) return;
    if (state.status === 'flying') {
        sub.textContent = 'Сейчас x' + Number(state.multiplier || 1).toFixed(2);
    } else if (state.status === 'crashed') {
        sub.textContent = 'Упало на x' + Number(state.crash_point || 1).toFixed(2);
    } else {
        sub.textContent = 'Взлёт через '
            + Math.max(0, Number(state.time_left) || 0).toFixed(1) + ' с';
    }
}

/** Новые записи live-фида превращаем в «вылетающие» плашки на графике. */
function rkSyncFeed(state) {
    const me = rkMyId();
    (state.live_feed || []).forEach(item => {
        const id = Number(item.id || 0);
        if (!id || rkSeenFeed.has(id)) return;
        rkSeenFeed.add(id);
        const mine = String(item.user_id) === me;
        rkPops.push({
            text: (mine ? '🎉 ' : '🔥 ') + (item.username || 'player')
                + ' забрал x' + Number(item.multiplier || 1).toFixed(2)
                + ' (+' + formatStars(item.win_amount) + ' ⭐)'
                + (item.auto ? ' · авто' : ''),
            mine: mine,
            auto: !!item.auto,
            t0: performance.now(),
            x: (rkBox.w || 320) * (0.24 + Math.random() * 0.22),
            y: (rkBox.h || 232) * (0.34 + Math.random() * 0.22),
        });
        if (rkPops.length > 14) rkPops.shift();
    });
}

// ==========================================================================
// 5. Управление: пресеты ставки, авто-забор и главная кнопка
// ==========================================================================

/** Текущая ставка из инпута (1..100000). */
function rkBetValue() {
    const input = document.getElementById('rocket-bet-input');
    const value = parseInt((input && input.value) || '', 10);
    return (isFinite(value) && value > 0) ? value : 50;
}

/** Цель авто-забора или null, если поле пустое/некорректное. */
function rkAutoValue() {
    const input = document.getElementById('rocket-auto-input');
    const value = parseFloat((input && input.value) || '');
    if (!isFinite(value)) return null;
    // Округляем ВВЕРХ (ceil), как на сервере: round() уводил бы 2.005 в 2.00,
    // и игрок получил бы авто-забор ниже заказанного.
    // Потолок 3.50 — сервер всё равно не выдаст краш выше (ROCKET_MAX_CRASH).
    return Math.min(3.5, Math.max(1.01, Math.ceil(value * 100) / 100));
}

/**
 * Быстрые кнопки +50/+100/+500/MAX.
 * delta > 0 — прибавить к текущей ставке, delta === 0 — вся доступная сумма.
 */
function rkQuickBet(delta) {
    const input = document.getElementById('rocket-bet-input');
    if (!input || input.disabled) return;
    let value = (delta === 0)
        ? normalizeStars(currentStars)                       // MAX: весь баланс
        : rkBetValue() + delta;
    value = Math.max(1, Math.min(100000, Math.floor(value) || 1));
    input.value = String(value);
    rkSaveBet(value);
    triggerHaptic('light');
    if (rkState) rkRenderButton(rkState);
}

function rkSaveBet(value) {
    try { localStorage.setItem(RK_BET_KEY, String(value)); } catch (e) { /* нет доступа */ }
}

/** Главная кнопка: «СДЕЛАТЬ СТАВКУ» / «ЗАБРАТЬ» / «РАКЕТА УПАЛА». */
function rkRenderButton(state) {
    const btn = document.getElementById('rocket-main-btn');
    const tip = document.getElementById('rocket-tip');
    if (!btn) return;
    const mine = rkMyBet(state);
    const mult = Number(state.multiplier) || 1;
    const stake = mine ? Number(mine.bet_amount || 0) : rkBetValue();
    const payout = Math.floor(stake * mult);

    let cls = 'rocket-main-btn';
    let text = 'СДЕЛАТЬ СТАВКУ';
    let disabled = false;

    if (state.status === 'waiting') {
        if (mine) {
            cls += ' is-wait';
            text = 'СТАВКА ' + formatStars(mine.bet_amount) + ' ⭐ ПРИНЯТА';
            disabled = true;
        } else {
            cls += ' is-bet';
            text = 'СДЕЛАТЬ СТАВКУ · ' + formatStars(stake) + ' ⭐';
        }
    } else if (state.status === 'flying') {
        if (mine && !mine.cashed_out) {
            cls += ' is-cashout';
            text = 'ЗАБРАТЬ ' + formatStars(payout) + ' ⭐';
        } else if (mine) {
            cls += ' is-done';
            text = 'ЗАБРАНО x' + Number(mine.win_multiplier || 1).toFixed(2)
                + ' · +' + formatStars(mine.win_amount) + ' ⭐';
            disabled = true;
        } else {
            cls += ' is-wait';
            text = 'ЖДИ СЛЕДУЮЩИЙ РАУНД';
            disabled = true;
        }
    } else if (mine && !mine.cashed_out) {
        cls += ' is-dead';
        text = 'РАКЕТА УПАЛА';
        disabled = true;
    } else if (mine) {
        cls += ' is-done';
        text = 'ВЫИГРЫШ +' + formatStars(mine.win_amount) + ' ⭐';
        disabled = true;
    } else {
        cls += ' is-dead';
        text = 'РАКЕТА УПАЛА НА x' + Number(state.crash_point || 1).toFixed(2);
        disabled = true;
    }

    if (btn.className !== cls) btn.className = cls;
    if (btn.textContent !== text) btn.textContent = text;
    btn.disabled = disabled;

    // Поля ставки живут только в окне приёма (и пока ставки ещё нет).
    const locked = state.status !== 'waiting' || !!mine;
    ['rocket-bet-input', 'rocket-auto-input'].forEach(id => {
        const el = document.getElementById(id);
        if (el) el.disabled = locked;
    });
    document.querySelectorAll('.rocket-chip-btn').forEach(el => { el.disabled = locked; });

    if (!tip) return;
    if (state.status === 'waiting' && !mine) {
        tip.textContent = 'Ставка принимается ещё '
            + Math.max(0, Number(state.time_left) || 0).toFixed(1)
            + ' с. Авто-забор сработает сам.';
    } else if (state.status === 'waiting') {
        tip.textContent = 'Ставка в игре. Ждём взлёта…';
    } else if (state.status === 'flying' && mine && !mine.cashed_out) {
        tip.textContent = 'Икс растёт: ' + mult.toFixed(2)
            + 'x. Забирай, пока ракета летит!';
    } else if (state.status === 'flying' && mine) {
        tip.textContent = 'Выигрыш зафиксирован — раунд идёт для остальных.';
    } else if (state.status === 'flying') {
        tip.textContent = 'Ставки следующего раунда — сразу после падения.';
    } else if (mine && mine.cashed_out) {
        tip.textContent = 'Падение на x' + Number(state.crash_point || 1).toFixed(2)
            + '. Ты успел забрать!';
    } else if (mine) {
        tip.textContent = 'Падение на x' + Number(state.crash_point || 1).toFixed(2)
            + '. Ставка сгорела — попробуй в следующем раунде.';
    } else {
        tip.textContent = 'Новый раунд начнётся через пару секунд.';
    }
}

/** Единая точка входа кнопки: ставка или забор — по текущей фазе. */
function rocketAction() {
    if (!rkState) return null;
    const mine = rkMyBet(rkState);
    if (rkState.status === 'waiting' && !mine) return rkPlaceBet();
    if (rkState.status === 'flying' && mine && !mine.cashed_out) return rkCashout();
    return null;
}

async function rkPlaceBet() {
    if (rkBetBusy) return;
    const bet = rkBetValue();
    if (bet < 1) { rkToast('Минимальная ставка — 1 ⭐'); return; }
    rkBetBusy = true;
    const btn = document.getElementById('rocket-main-btn');
    if (btn) btn.disabled = true;
    triggerHaptic('medium');
    try {
        const data = await apiFetch('/api/rocket/bet', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ bet_amount: bet, auto_cashout: rkAutoValue() }),
        });
        if (data && typeof data.new_balance === 'number') rkSetBalance(data.new_balance);
        if (data && data.state) rkApply(data.state);
        rkSaveBet(bet);
        rkToast('✅ Ставка ' + formatStars(bet) + ' ⭐ принята');
    } catch (e) {
        rkToast((e && e.message) ? e.message : 'Ставка не прошла — попробуйте ещё раз');
    } finally {
        rkBetBusy = false;
        if (rkState) rkRenderButton(rkState);
    }
}

async function rkCashout() {
    if (rkCashBusy) return;
    rkCashBusy = true;
    const btn = document.getElementById('rocket-main-btn');
    if (btn) btn.disabled = true;
    triggerHaptic('medium');
    try {
        const data = await apiFetch('/api/rocket/cashout', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({}),
        });
        if (data && typeof data.new_balance === 'number') rkSetBalance(data.new_balance);
        if (data) rkCelebrate(data.win_amount, data.win_multiplier);
    } catch (e) {
        rkToast((e && e.message) ? e.message : 'Не удалось забрать выигрыш');
    } finally {
        rkCashBusy = false;
        if (rkState) rkRenderButton(rkState);
    }
}

/** Салют из монет + гаптик 'success' после забора выигрыша. */
function rkCelebrate(winAmount, multiplier) {
    rkSpawnCoins();
    triggerHaptic('success');
    rkToast('🎉 Выигрыш ' + formatStars(winAmount) + ' ⭐ (x'
        + Number(multiplier || 1).toFixed(2) + ') зачислен!');
}

function rkSpawnCoins() {
    const box = document.getElementById('rocket-coins');
    if (!box) return;
    box.textContent = '';
    for (let i = 0; i < RK_COINS; i++) {
        const coin = document.createElement('span');
        coin.className = 'rocket-coin';
        coin.textContent = (i % 3 === 0) ? '🪙' : '⭐';
        coin.style.left = (4 + Math.random() * 92) + '%';
        coin.style.animationDuration = (1.1 + Math.random() * 0.7) + 's';
        coin.style.animationDelay = (Math.random() * 0.35) + 's';
        coin.style.fontSize = (14 + Math.random() * 12) + 'px';
        box.appendChild(coin);
    }
    setTimeout(() => { box.textContent = ''; }, 2000);
}

// ==========================================================================
// 6. Canvas: кривая взлёта, ракета, взрыв и всплывающие плашки кэшаутов
// ==========================================================================

function rkInitCanvas() {
    if (!rkCanvas) rkCanvas = document.getElementById('rocket-canvas');
    if (!rkCanvas) return false;
    if (!rkCtx) rkCtx = rkCanvas.getContext('2d');
    rkResizeCanvas();
    return !!rkCtx;
}

function rkResizeCanvas() {
    if (!rkCanvas) return;
    const rect = rkCanvas.getBoundingClientRect();
    if (!rect.width || !rect.height) return;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    rkBox = { w: rect.width, h: rect.height, dpr: dpr };
    rkCanvas.width = Math.round(rect.width * dpr);
    rkCanvas.height = Math.round(rect.height * dpr);
}

function rkStartCanvas() {
    if (rkRaf !== null || !rkInitCanvas()) return;
    window.addEventListener('resize', rkResizeCanvas);
    const loop = (now) => {
        try {
            rkDraw(now);
        } catch (e) {
            rkStopCanvas();
            console.warn('[ROCKET] отрисовка остановлена:', e);
            return;
        }
        rkRaf = requestAnimationFrame(loop);
    };
    rkRaf = requestAnimationFrame(loop);
}

function rkStopCanvas() {
    if (rkRaf !== null) cancelAnimationFrame(rkRaf);
    rkRaf = null;
    window.removeEventListener('resize', rkResizeCanvas);
}

/**
 * Геометрия графика: X — скользящее окно времени полёта, Y — log-шкала икса.
 * Логарифм нужен, чтобы иксы от 1.00x до 50x помещались в сцену: на линейной
 * шкале кривая улетала бы за верхний край уже на третьей секунде полёта.
 */
function rkGeometry() {
    const w = rkBox.w || 320;
    const h = rkBox.h || 232;
    const padX = 18;
    const baseY = h - 34;                 // линия «земли»
    const topY = h * 0.36;                // верхняя зона под иксы
    const logMax = Math.log(RK_Y_MAX);
    const last = rkCurve[rkCurve.length - 1];
    const tNow = last ? last.t : 0;
    const tMax = Math.max(RK_TIME_WINDOW * 0.32, tNow);
    const tMin = Math.max(0, tMax - RK_TIME_WINDOW);
    return {
        w: w, h: h, padX: padX, baseY: baseY, topY: topY,
        tMin: tMin, tMax: tMax, logMax: logMax,
        x: (t) => padX + ((t - tMin) / Math.max(0.001, tMax - tMin))
            * (w - padX * 2),
        y: (m) => baseY - (Math.log(Math.max(1, m)) / logMax)
            * (baseY - topY),
    };
}

/** Фоновая «звёздная пыль» — даёт сцене глубину. */
function rkDrawStars(ctx, w, h, now) {
    ctx.save();
    ctx.fillStyle = '#ffffff';
    for (let i = 0; i < 26; i++) {
        const sx = ((i * 97) % 100) / 100 * w;
        const sy = ((i * 53) % 100) / 100 * h * 0.8;
        ctx.globalAlpha = 0.05 + (0.25 + 0.25 * Math.sin(now / 900 + i)) * 0.12;
        ctx.fillRect(sx, sy, 1.4, 1.4);
    }
    ctx.restore();
}

/** Тонкая сетка иксов: по ней читается высота полёта. */
function rkDrawGrid(ctx, geo) {
    ctx.save();
    ctx.strokeStyle = 'rgba(157, 0, 255, 0.16)';
    ctx.fillStyle = 'rgba(255, 255, 255, 0.26)';
    ctx.lineWidth = 1;
    ctx.font = '9px Inter, sans-serif';
    ctx.textAlign = 'left';
    [1.1, 1.25, 1.5, 2, 2.5, 3].forEach(mark => {
        const y = Math.round(geo.y(mark)) + 0.5;
        ctx.beginPath();
        ctx.moveTo(geo.padX, y);
        ctx.lineTo(geo.w - geo.padX, y);
        ctx.stroke();
        ctx.fillText(mark + 'x', geo.padX + 3, y - 3);
    });
    ctx.restore();
}

/** Фаза ожидания: пульсирующая неоновая «взлётная полоса» у земли. */
function rkDrawPad(ctx, geo, now) {
    const pulse = 0.5 + 0.5 * Math.sin(now / 340);
    const grad = ctx.createLinearGradient(geo.padX, 0, geo.w - geo.padX, 0);
    grad.addColorStop(0, 'rgba(157, 0, 255, 0.05)');
    grad.addColorStop(0.5, 'rgba(157, 0, 255,' + (0.18 + pulse * 0.22) + ')');
    grad.addColorStop(1, 'rgba(157, 0, 255, 0.05)');
    ctx.save();
    ctx.fillStyle = grad;
    ctx.fillRect(geo.padX, geo.baseY - 3, geo.w - geo.padX * 2, 3);
    ctx.restore();
}

/** Искры неонового шлейфа за ракетой. */
function rkSpawnTrail(dt, status) {
    if (status !== 'flying') return;
    for (let i = 0; i < 3; i++) {
        const a = rkTip.a + Math.PI + (Math.random() - 0.5) * 0.7;
        const speed = 40 + Math.random() * 90;
        rkTrail.push({
            x: rkTip.x, y: rkTip.y,
            vx: Math.cos(a) * speed, vy: Math.sin(a) * speed,
            life: 1, r: 1 + Math.random() * 2.2,
        });
    }
    for (let i = rkTrail.length - 1; i >= 0; i--) {
        const p = rkTrail[i];
        p.x += p.vx * dt;
        p.y += p.vy * dt;
        p.vy += 120 * dt;                  // лёгкое «оседание» искр
        p.life -= dt * 1.7;
        if (p.life <= 0) rkTrail.splice(i, 1);
    }
    if (rkTrail.length > 140) rkTrail.splice(0, rkTrail.length - 140);
}

function rkDrawTrail(ctx) {
    ctx.save();
    ctx.globalCompositeOperation = 'lighter';
    for (let i = 0; i < rkTrail.length; i++) {
        const p = rkTrail[i];
        ctx.globalAlpha = Math.max(0, p.life) * 0.75;
        ctx.fillStyle = p.life > 0.55 ? '#9D00FF' : '#00FF88';
        ctx.beginPath();
        ctx.arc(p.x, p.y, p.r, 0, Math.PI * 2);
        ctx.fill();
    }
    ctx.restore();
}

/** Светящаяся кривая взлёта с градиентом по высоте. */
function rkDrawCurve(ctx, geo) {
    if (rkCurve.length < 2) return;
    const grad = ctx.createLinearGradient(geo.padX, geo.baseY, geo.padX, geo.topY);
    grad.addColorStop(0, 'rgba(157, 0, 255, 0.95)');
    grad.addColorStop(0.6, 'rgba(157, 0, 255, 0.85)');
    grad.addColorStop(1, 'rgba(0, 255, 136, 0.95)');
    ctx.save();
    ctx.shadowColor = 'rgba(157, 0, 255, 0.85)';
    ctx.shadowBlur = 16;
    ctx.strokeStyle = grad;
    ctx.lineWidth = 3;
    ctx.lineJoin = 'round';
    ctx.beginPath();
    rkCurve.forEach((p, i) => {
        const x = geo.x(p.t);
        const y = geo.y(p.m);
        if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
    });
    ctx.stroke();
    ctx.restore();
}

/** Корпус ракеты: треугольник по касательной + неоновое пламя. */
function rkDrawRocket(ctx, now, status) {
    const flying = status === 'flying';
    const pulse = 0.5 + 0.5 * Math.sin(now / 130);

    ctx.save();
    ctx.translate(rkTip.x, rkTip.y);
    ctx.rotate(rkTip.a);

    if (flying) {                         // пламя выхлопа
        const len = 12 + pulse * 10;
        const flame = ctx.createLinearGradient(0, 0, -len, 0);
        flame.addColorStop(0, 'rgba(0, 255, 136, 0.95)');
        flame.addColorStop(1, 'rgba(157, 0, 255, 0)');
        ctx.fillStyle = flame;
        ctx.beginPath();
        ctx.moveTo(0, 5);
        ctx.lineTo(-len, 0);
        ctx.lineTo(0, -5);
        ctx.closePath();
        ctx.fill();
    }

    ctx.shadowColor = 'rgba(157, 0, 255, 0.95)';
    ctx.shadowBlur = 14 + pulse * 8;
    ctx.fillStyle = '#f4ecff';
    ctx.beginPath();
    ctx.moveTo(12, 0);
    ctx.lineTo(-8, 7);
    ctx.lineTo(-4, 0);
    ctx.lineTo(-8, -7);
    ctx.closePath();
    ctx.fill();

    ctx.shadowBlur = 8;                   // иллюминатор
    ctx.fillStyle = '#00FF88';
    ctx.beginPath();
    ctx.arc(2, 0, 2.6, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();

    // Гало вокруг «головы» ракеты
    ctx.save();
    ctx.globalCompositeOperation = 'lighter';
    const halo = ctx.createRadialGradient(rkTip.x, rkTip.y, 0,
                                          rkTip.x, rkTip.y, 26 + pulse * 10);
    halo.addColorStop(0, 'rgba(255, 255, 255, 0.35)');
    halo.addColorStop(0.4, 'rgba(157, 0, 255, 0.28)');
    halo.addColorStop(1, 'rgba(157, 0, 255, 0)');
    ctx.fillStyle = halo;
    ctx.beginPath();
    ctx.arc(rkTip.x, rkTip.y, 26 + pulse * 10, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();
}

/** Взрыв: расходящиеся кольца + раскалённое ядро ~0.9 с после падения. */
function rkDrawExplosion(ctx, now) {
    if (!rkCrashAt) return;
    const t = (now - rkCrashAt) / 1000;
    if (t > 0.9) return;
    const progress = Math.min(1, t / 0.8);
    ctx.save();
    ctx.globalCompositeOperation = 'lighter';
    for (let i = 0; i < 3; i++) {
        const local = Math.max(0, progress - i * 0.18);
        ctx.globalAlpha = Math.max(0, 0.55 - local * 0.55);
        ctx.strokeStyle = i === 1 ? '#FFD700' : '#ff5d73';
        ctx.lineWidth = 3 - i;
        ctx.beginPath();
        ctx.arc(rkTip.x, rkTip.y, 6 + local * 78, 0, Math.PI * 2);
        ctx.stroke();
    }
    ctx.globalAlpha = Math.max(0, 0.9 - progress);
    const core = ctx.createRadialGradient(rkTip.x, rkTip.y, 0, rkTip.x, rkTip.y, 30);
    core.addColorStop(0, 'rgba(255, 255, 255, 0.95)');
    core.addColorStop(0.5, 'rgba(255, 120, 60, 0.6)');
    core.addColorStop(1, 'rgba(255, 60, 92, 0)');
    ctx.fillStyle = core;
    ctx.beginPath();
    ctx.arc(rkTip.x, rkTip.y, 30, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();
}

/** Всплывающие плашки: «🔥 @alex забрал x3.20 (+450 Stars)» прямо на Canvas. */
function rkDrawPops(ctx, now) {
    for (let i = rkPops.length - 1; i >= 0; i--) {
        const item = rkPops[i];
        const p = (now - item.t0) / RK_FEED_MS;
        if (p >= 1) { rkPops.splice(i, 1); continue; }
        // Плавное появление в начале и затухание к концу жизни плашки.
        const alpha = p < 0.15 ? p / 0.15 : (1 - (p - 0.15) / 0.85);
        ctx.save();
        ctx.globalAlpha = Math.max(0, alpha);
        ctx.font = '600 11px Inter, sans-serif';
        ctx.textAlign = 'left';
        ctx.shadowColor = item.mine ? 'rgba(0, 255, 136, 0.95)'
            : (item.auto ? 'rgba(255, 215, 0, 0.95)' : 'rgba(157, 0, 255, 0.9)');
        ctx.shadowBlur = 12;
        ctx.fillStyle = item.mine ? '#00FF88'
            : (item.auto ? '#FFD700' : '#efe4ff');
        ctx.fillText(item.text, item.x + p * 24, item.y - p * 44);
        ctx.restore();
    }
}

/** Кадр отрисовки сцены. */
function rkDraw(now) {
    const ctx = rkCtx;
    if (!ctx) return;
    if (!rkBox.w) rkResizeCanvas();
    const geo = rkGeometry();
    const dt = rkLastFrame ? Math.min(0.05, (now - rkLastFrame) / 1000) : 0.016;
    rkLastFrame = now;

    ctx.setTransform(rkBox.dpr || 1, 0, 0, rkBox.dpr || 1, 0, 0);
    ctx.clearRect(0, 0, geo.w, geo.h);

    const status = rkState ? rkState.status : 'waiting';
    rkDrawStars(ctx, geo.w, geo.h, now);
    rkDrawGrid(ctx, geo);

    if (status === 'waiting') {
        rkDrawPad(ctx, geo, now);
        rkTip = { x: geo.padX, y: geo.baseY, a: -0.85 };
    } else {
        rkDrawCurve(ctx, geo);
        // «Голова» ракеты — последняя точка кривой; угол по касательной.
        const last = rkCurve[rkCurve.length - 1];
        if (last) {
            const prev = rkCurve[Math.max(0, rkCurve.length - 4)];
            rkTip = {
                x: geo.x(last.t),
                y: geo.y(last.m),
                a: Math.atan2(geo.y(last.m) - geo.y(prev.m),
                              Math.max(0.001, geo.x(last.t) - geo.x(prev.t))),
            };
        }
        rkSpawnTrail(dt, status);
        rkDrawTrail(ctx);
        rkDrawRocket(ctx, now, status);
    }

    rkDrawExplosion(ctx, now);
    rkDrawPops(ctx, now);
}

// ==========================================================================
// 7. Инициализация экрана
// ==========================================================================

function rkRestoreBet() {
    const input = document.getElementById('rocket-bet-input');
    if (!input) return;
    const saved = parseInt(localStorage.getItem(RK_BET_KEY) || '', 10);
    input.value = String(isFinite(saved) && saved > 0
        ? Math.min(100000, saved) : 50);
}

function initRocket() {
    rkRestoreBet();

    const betInput = document.getElementById('rocket-bet-input');
    if (betInput) {
        betInput.addEventListener('change', () => {
            const value = Math.max(1, Math.min(100000,
                Math.floor(Number(betInput.value) || 0) || 1));
            betInput.value = String(value);
            rkSaveBet(value);
            if (rkState) rkRenderButton(rkState);
        });
    }
    const autoInput = document.getElementById('rocket-auto-input');
    if (autoInput) autoInput.addEventListener('change', rkAutoValue);

    const page = document.getElementById('page-rocket');
    if (page && page.classList.contains('active')) rkActivate();
}

// --- Экспорт в window (inline-обработчики onclick из index.html) ---------
window.rkOnPageChange = rkOnPageChange;
window.rocketQuickBet = rkQuickBet;
window.rocketAction = rocketAction;
window.initRocket = initRocket;

if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', initRocket);
} else {
    initRocket();
}

