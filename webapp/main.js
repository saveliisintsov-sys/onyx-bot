let currentStars = parseInt(localStorage.getItem('onyx_stars')) || 1250;
let isSpinning = false;
let fastSpinEnabled = localStorage.getItem('onyx_fast_spin') === 'true';
let animationFrameId;
let isSubscribed = false;
let freeSpinAvailable = localStorage.getItem('onyx_free_spin_available') !== 'false';
let nextFreeSpinTime = parseInt(localStorage.getItem('onyx_next_free_spin')) || 0;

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
                <img src="telegram_star.png" class="spin-star-icon" alt="Stars">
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
// TGS / LOTTIE ANIMATION LOADER
// ==========================================
async function loadAnimationAsset(containerId, url, fallbackUrl = '') {
    const container = document.getElementById(containerId);
    if (!container) return;

    const defaultFallback = 'telegram_star.png'; // Заглушка, если ничего нет
    const finalFallback = fallbackUrl || defaultFallback;

    try {
        if (url.endsWith('.json')) {
            const response = await fetch(url).catch(e => {
                throw new Error(`Fetch error: ${e.message}`);
            });
            if (!response.ok) throw new Error(`HTTP error! status: ${response.status}`);
            const animationData = await response.json();
            
            // Remove background, pattern, and color icon layers to keep only the gift and ensure transparency
            if (animationData && animationData.layers) {
                animationData.layers = animationData.layers.filter(layer => {
                    const name = (layer.nm || '').toLowerCase();
                    return !name.includes('background') && !name.includes('pattern') && !name.includes('color icon');
                });
            }

           // 1. Убиваем старую анимацию в этом контейнере
        if (container.lastAnim) { 
            container.lastAnim.destroy(); 
        }

        const anim = lottie.loadAnimation({
            container: container,
            renderer: 'canvas',
            loop: true,
            autoplay: true,
            animationData: animationData,
            rendererSettings: {
                clearCanvas: true,
                progressiveLoad: true,
                subframe: false, // <-- отключаем микрокадры для Android
                preserveAspectRatio: 'xMidYMid meet'
            }
        });
        
        // 2. Сохраняем новую анимацию, чтобы удалить её в следующий раз
        container.lastAnim = anim;
            
            anim.addEventListener('DOMLoaded', () => {
                const fallbackImg = document.getElementById(`fallback-${containerId}`);
                if (fallbackImg) fallbackImg.style.display = 'none';
            });
            
            if ('IntersectionObserver' in window) {
                const observer = new IntersectionObserver((entries) => {
                    entries.forEach(entry => {
                        if (entry.isIntersecting) {
                            anim.play();
                        } else {
                            anim.pause();
                        }
                    });
                }, { threshold: 0.1 });
                observer.observe(container);
            }
            return;
        }

        const response = await fetch(url).catch(e => {
            throw new Error(`Fetch error: ${e.message}`);
        });
        if (!response.ok) throw new Error(`HTTP error! status: ${response.status}`);
        const arrayBuffer = await response.arrayBuffer();
        // .tgs is gzipped lottie json
        const decompressed = pako.ungzip(new Uint8Array(arrayBuffer), { to: 'string' });
        const animationData = JSON.parse(decompressed);
        
        // Remove background for .tgs as well just in case
        if (animationData && animationData.layers) {
            animationData.layers = animationData.layers.filter(layer => {
                const name = (layer.nm || '').toLowerCase();
                return !name.includes('background') && !name.includes('pattern') && !name.includes('color icon');
            });
        }

        const anim = lottie.loadAnimation({
            container: container,
            renderer: 'canvas',
            loop: true,
            autoplay: true,
            animationData: animationData,
            rendererSettings: {
                clearCanvas: true,
                progressiveLoad: true,
                preserveAspectRatio: 'xMidYMid meet'
            }
        });
        
        anim.addEventListener('DOMLoaded', () => {
            const fallbackImg = document.getElementById(`fallback-${containerId}`);
            if (fallbackImg) fallbackImg.style.display = 'none';
        });
        
        if ('IntersectionObserver' in window) {
            const observer = new IntersectionObserver((entries) => {
                entries.forEach(entry => {
                    if (entry.isIntersecting) {
                        anim.play();
                    } else {
                        anim.pause();
                    }
                });
            }, { threshold: 0.1 });
            observer.observe(container);
        }
    } catch (error) {
        console.error(`Ошибка загрузки анимации: Не удалось получить данные. URL: ${url}`, error);
        
        // Удаляем контейнер анимации, если он есть, чтобы он не мешал картинке
        container.innerHTML = `<img src="${finalFallback}" style="width: 100%; height: 100%; object-fit: contain;" alt="Fallback Asset" onerror="this.src='${defaultFallback}'; this.onerror=null;">`;
    }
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
    premium: {
        price: 300,
        sectors: [
            { type: 'nft', value: 1, label: 'Golden Onyx', iconPath: 'gold_nft.png', emoji: '👑' },
            { type: 'nft', value: 1, label: 'Cyber Car', iconPath: 'cyber_car_nft.png', emoji: '🏎️' },
            { type: 'stars', value: 500, label: '+500 Stars', iconPath: 'telegram_star.png', emoji: '⭐' },
            { type: 'nft', value: 1, label: 'Legendary Box', iconPath: 'legendary_box.png', emoji: '🎁' }
        ]
    }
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
        const imgUrl = (sector.iconPath.endsWith('.tgs') || sector.iconPath.endsWith('.json')) 
                       ? (sector.fallbackImage || sector.iconPath) 
                       : sector.iconPath;
        img.src = imgUrl;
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

    // Принудительно делаем трек flex-контейнером, чтобы элементы выстраивались в ряд
    track.style.display = 'flex';
    track.style.alignItems = 'center';
    track.style.height = '180px'; // Подстроено под новую сетку
    
    const numSectors = sectors.length;
    const repetitions = 35; 
    
    const LOTTIE_MAP = {
        'candycane_nft.png': { lottie: 'https://nft.fragment.com/gift/candycane-48111.lottie.json', fallback: 'https://nft.fragment.com/gift/candycane-48111.medium.jpg' },
        'tama_gadget_nft.png': { lottie: 'https://nft.fragment.com/gift/tamagadget-111.lottie.json', fallback: 'https://nft.fragment.com/gift/tamagadget-111.medium.jpg' },
        'valentine_box_nft.png': { lottie: 'https://nft.fragment.com/gift/valentinebox-8517.lottie.json', fallback: 'https://nft.fragment.com/gift/valentinebox-8517.medium.jpg' },
        'snake_box_nft.png': { lottie: 'https://nft.fragment.com/gift/snakebox-352.lottie.json', fallback: 'https://nft.fragment.com/gift/snakebox-352.medium.jpg' },
        'snoop_cigar_nft.png': { lottie: 'https://nft.fragment.com/gift/snoopcigar-34069.lottie.json', fallback: 'https://nft.fragment.com/gift/snoopcigar-34069.medium.jpg' },
        'evil_eye_nft.png': { lottie: 'https://nft.fragment.com/gift/evileye-17000.lottie.json', fallback: 'https://nft.fragment.com/gift/evileye-17000.medium.jpg' },
        'diamond_ring_nft.png': { lottie: 'https://nft.fragment.com/gift/diamondring-2217.lottie.json', fallback: 'https://nft.fragment.com/gift/diamondring-2217.medium.jpg' },
        'signet_ring_nft.png': { lottie: 'https://nft.fragment.com/gift/signetring-742.lottie.json', fallback: 'https://nft.fragment.com/gift/signetring-742.medium.jpg' }
    };
    
    for (let r = 0; r < repetitions; r++) {
        sectors.forEach((sector) => {
            const el = document.createElement('div');
            el.className = 'roulette-item';
            
            // Жестко задаем размеры и flex-правила, чтобы блоки призов не схлопывались в 0
            el.style.width = ITEM_WIDTH + 'px';
            el.style.height = '180px';
            el.style.display = 'flex';
            el.style.alignItems = 'center';
            el.style.justifyContent = 'center';
            el.style.flexShrink = '0';
            
            let innerHTML = `<div class="roulette-item-inner" style="display: flex; align-items: center; justify-content: center; width: 100%; height: 100%; background: transparent;">`;
            
            let animId = null;
            let lottieUrl = null;
            let lottieFallback = null;
            
            if (sector.iconPath) {
                const mappedLottie = LOTTIE_MAP[sector.iconPath];
                const isAnim = sector.iconPath.endsWith('.tgs') || sector.iconPath.endsWith('.json') || mappedLottie;
                
                if (isAnim) {
                    animId = `roulette-anim-${r}-${Math.random().toString(36).substring(2, 9)}`;
                    lottieUrl = mappedLottie ? mappedLottie.lottie : sector.iconPath;
                    lottieFallback = mappedLottie ? mappedLottie.fallback : sector.fallbackImage;
                    
                    innerHTML += `
                        <div style="position: relative; width: 160px; height: 160px;">
                            ${lottieFallback ? `<img id="fallback-${animId}" src="${lottieFallback}" style="position: absolute; top: 0; left: 0; width: 100%; height: 100%; object-fit: contain; z-index: 1;">` : ''}
                            <div id="${animId}" style="position: absolute; top: 0; left: 0; width: 100%; height: 100%; background: transparent; z-index: 2;"></div>
                        </div>
                    `;
                } else {
                    innerHTML += `<img src="${sector.iconPath}" alt="${sector.label}" style="width: 160px; height: 160px; object-fit: contain; display: block;" onerror="this.style.display='none'; this.nextElementSibling.style.display='block';">
                                  <span class="roulette-item-emoji" style="display:none; font-size: 50px;">${sector.emoji}</span>`;
                }
            } else {
                innerHTML += `<span class="roulette-item-emoji" style="font-size: 50px;">${sector.emoji}</span>`;
            }
            innerHTML += `</div>`;
            
            el.innerHTML = innerHTML;
            track.appendChild(el);
            trackItems.push(el);
            
            if (animId && lottieUrl) {
                loadAnimationAsset(animId, lottieUrl, lottieFallback);
            }
        });
    }
    
    const baseRepetition = 5;
    currentTrackPosition = baseRepetition * numSectors * ITEM_WIDTH;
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
    
    const LOTTIE_MAP = {
        'candycane_nft.png': { lottie: 'https://nft.fragment.com/gift/candycane-48111.lottie.json', fallback: 'https://nft.fragment.com/gift/candycane-48111.medium.jpg' },
        'tama_gadget_nft.png': { lottie: 'https://nft.fragment.com/gift/tamagadget-111.lottie.json', fallback: 'https://nft.fragment.com/gift/tamagadget-111.medium.jpg' },
        'valentine_box_nft.png': { lottie: 'https://nft.fragment.com/gift/valentinebox-8517.lottie.json', fallback: 'https://nft.fragment.com/gift/valentinebox-8517.medium.jpg' },
        'snake_box_nft.png': { lottie: 'https://nft.fragment.com/gift/snakebox-352.lottie.json', fallback: 'https://nft.fragment.com/gift/snakebox-352.medium.jpg' },
        'snoop_cigar_nft.png': { lottie: 'https://nft.fragment.com/gift/snoopcigar-34069.lottie.json', fallback: 'https://nft.fragment.com/gift/snoopcigar-34069.medium.jpg' },
        'evil_eye_nft.png': { lottie: 'https://nft.fragment.com/gift/evileye-17000.lottie.json', fallback: 'https://nft.fragment.com/gift/evileye-17000.medium.jpg' },
        'diamond_ring_nft.png': { lottie: 'https://nft.fragment.com/gift/diamondring-2217.lottie.json', fallback: 'https://nft.fragment.com/gift/diamondring-2217.medium.jpg' },
        'signet_ring_nft.png': { lottie: 'https://nft.fragment.com/gift/signetring-742.lottie.json', fallback: 'https://nft.fragment.com/gift/signetring-742.medium.jpg' }
    };
    
    const modalImage = document.getElementById('modal-image');
    if (modalImage) {
        let imgContainer = modalImage.parentElement;
        if (imgContainer.className !== 'modal-image-container') {
            imgContainer = document.createElement('div');
            imgContainer.className = 'modal-image-container';
            imgContainer.style.position = 'relative';
            imgContainer.style.display = 'flex';
            imgContainer.style.justifyContent = 'center';
            modalImage.parentNode.insertBefore(imgContainer, modalImage);
            imgContainer.appendChild(modalImage);
        }
        
        // Remove old animation container if exists
        const oldAnim = document.getElementById('modal-anim-container');
        if (oldAnim) oldAnim.remove();
        const oldAnimWrapper = document.getElementById('modal-anim-wrapper');
        if (oldAnimWrapper) oldAnimWrapper.remove();
        
        let imageUrl = typeof sectorOrUrl === 'string' ? sectorOrUrl : null;
        let isAnim = false;
        let fallbackUrl = null;
        
        if (sectorOrUrl && typeof sectorOrUrl === 'object') {
            imageUrl = sectorOrUrl.iconPath;
            fallbackUrl = sectorOrUrl.fallbackImage;
        }
        
        const mappedLottie = imageUrl ? LOTTIE_MAP[imageUrl] : null;
        if (mappedLottie) {
            isAnim = true;
            fallbackUrl = mappedLottie.fallback;
            imageUrl = mappedLottie.lottie;
        } else if (imageUrl && (imageUrl.endsWith('.tgs') || imageUrl.endsWith('.json'))) {
            isAnim = true;
        }

        if (imageUrl) {
            if (isAnim) {
                modalImage.style.display = 'none';
                const animWrapper = document.createElement('div');
                animWrapper.style.position = 'relative';
                animWrapper.style.width = '160px';
                animWrapper.style.height = '160px';
                animWrapper.className = 'impulse';
                animWrapper.id = 'modal-anim-wrapper';

                if (fallbackUrl) {
                    const fallbackImg = document.createElement('img');
                    fallbackImg.id = 'fallback-modal-anim-container';
                    fallbackImg.src = fallbackUrl;
                    fallbackImg.style.position = 'absolute';
                    fallbackImg.style.top = '0';
                    fallbackImg.style.left = '0';
                    fallbackImg.style.width = '100%';
                    fallbackImg.style.height = '100%';
                    fallbackImg.style.objectFit = 'contain';
                    fallbackImg.style.zIndex = '1';
                    animWrapper.appendChild(fallbackImg);
                }

                const animContainer = document.createElement('div');
                animContainer.id = 'modal-anim-container';
                animContainer.style.position = 'absolute';
                animContainer.style.top = '0';
                animContainer.style.left = '0';
                animContainer.style.width = '100%';
                animContainer.style.height = '100%';
                animContainer.style.zIndex = '2';
                animWrapper.appendChild(animContainer);

                imgContainer.appendChild(animWrapper);
                loadAnimationAsset('modal-anim-container', imageUrl, fallbackUrl);
            } else {
                modalImage.style.display = '';
                modalImage.src = imageUrl;
                modalImage.classList.add('show');
                // Remove impulse to re-trigger
                modalImage.classList.remove('impulse');
                // Force reflow
                void modalImage.offsetWidth;
                modalImage.classList.add('impulse');
                modalImage.onerror = () => { modalImage.style.display = 'none'; };
            }
            triggerConfetti(imgContainer);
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

function startReactor() {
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
    
    if (currentStars < price) {
        openModalWindow("ОШИБКА", "Недостаточно ⭐️ для запуска рулетки!", "ЗАКРЫТЬ", "close");
        return;
    }
    
    currentStars -= price;
    document.getElementById('stars-value').innerText = currentStars.toLocaleString('ru-RU');
    
    if (freeSpinAvailable) {
        freeSpinAvailable = false;
        nextFreeSpinTime = Date.now() + 24 * 60 * 60 * 1000;
        localStorage.setItem('onyx_free_spin_available', 'false');
        localStorage.setItem('onyx_next_free_spin', nextFreeSpinTime.toString());
        updateSpinUI();
        updateTimer();
    }
    
    isSpinning = true;
    trackItems.forEach(item => {
        const inner = item.querySelector('.roulette-item-inner');
        if (inner) inner.style.transform = 'translate3d(0, 0px, 0)';
    });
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
    
    if (sector.type === 'stars') {
        currentStars += sector.value;
        if (typeof updateStarsDisplay === 'function') updateStarsDisplay();
        openModalWindow("Вы выиграли!", "Вам начислено " + sector.label + "!", "Забрать приз", "claim_prize", sector);
    } else if (sector.type === 'ticket') {
        currentStars += 10; 
        if (typeof updateStarsDisplay === 'function') updateStarsDisplay();
        openModalWindow("Вы выиграли!", "🎫 Выбили Lucky Ticket! Прокрутка компенсирована — вращайте рулетку снова!", "Забрать приз", "claim_prize", sector);
    } else if (sector.type === 'nft') {
        if (typeof addToInventory === 'function') addToInventory(sector);
        openModalWindow("Вы выиграли!", "🔥 Отлично! Выигран артефакт: " + sector.label + "! Проверьте ваш инвентарь.", "Забрать приз", "claim_prize", sector);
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
        'Tama Gadget': 120,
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
    
    const LOTTIE_MAP = {
        'candycane_nft.png': { lottie: 'https://nft.fragment.com/gift/candycane-48111.lottie.json', fallback: 'https://nft.fragment.com/gift/candycane-48111.medium.jpg' },
        'tama_gadget_nft.png': { lottie: 'https://nft.fragment.com/gift/tamagadget-111.lottie.json', fallback: 'https://nft.fragment.com/gift/tamagadget-111.medium.jpg' },
        'valentine_box_nft.png': { lottie: 'https://nft.fragment.com/gift/valentinebox-8517.lottie.json', fallback: 'https://nft.fragment.com/gift/valentinebox-8517.medium.jpg' },
        'snake_box_nft.png': { lottie: 'https://nft.fragment.com/gift/snakebox-352.lottie.json', fallback: 'https://nft.fragment.com/gift/snakebox-352.medium.jpg' },
        'snoop_cigar_nft.png': { lottie: 'https://nft.fragment.com/gift/snoopcigar-34069.lottie.json', fallback: 'https://nft.fragment.com/gift/snoopcigar-34069.medium.jpg' },
        'evil_eye_nft.png': { lottie: 'https://nft.fragment.com/gift/evileye-17000.lottie.json', fallback: 'https://nft.fragment.com/gift/evileye-17000.medium.jpg' },
        'diamond_ring_nft.png': { lottie: 'https://nft.fragment.com/gift/diamondring-2217.lottie.json', fallback: 'https://nft.fragment.com/gift/diamondring-2217.medium.jpg' },
        'signet_ring_nft.png': { lottie: 'https://nft.fragment.com/gift/signetring-742.lottie.json', fallback: 'https://nft.fragment.com/gift/signetring-742.medium.jpg' }
    };
    
    if (inventory.length === 0) {
        grid.style.display = 'none';
        if (emptyState) emptyState.style.display = 'block';
    } else {
        grid.style.display = 'flex';
        if (emptyState) emptyState.style.display = 'none';
        
        const animationsToLoad = [];
        
        grid.innerHTML = inventory.map((item, index) => {
            const val = getExchangeValue(item);
            
            const mappedLottie = item.iconPath ? LOTTIE_MAP[item.iconPath] : null;
            const isAnim = item.iconPath && (item.iconPath.endsWith('.tgs') || item.iconPath.endsWith('.json') || mappedLottie);
            const assetId = `inventory-asset-${index}`;
            
            let assetHtml = '';
            if (!item.iconPath || item.iconPath === 'INSERT_TGS_URL' || item.iconPath === '') {
                console.error(`Missing or broken iconPath for item: ${item.label} (Index: ${index})`, item);
                assetHtml = `<div class="inventory-item-asset placeholder-item" style="background: rgba(255,255,255,0.05); border: 1px dashed rgba(255,255,255,0.2); border-radius: 12px;"></div>`;
            } else if (isAnim) {
                const lottieUrl = mappedLottie ? mappedLottie.lottie : item.iconPath;
                const fallbackUrl = mappedLottie ? mappedLottie.fallback : item.fallbackImage;
                assetHtml = `
                    <div class="inventory-item-asset" style="position: relative; background: transparent;">
                        ${fallbackUrl ? `<img id="fallback-${assetId}" src="${fallbackUrl}" style="position: absolute; top: 0; left: 0; width: 100%; height: 100%; object-fit: contain; z-index: 1;">` : ''}
                        <div id="${assetId}" style="position: absolute; top: 0; left: 0; width: 100%; height: 100%; z-index: 2;"></div>
                    </div>
                `;
                animationsToLoad.push({ id: assetId, url: lottieUrl, fallback: fallbackUrl });
            } else {
                assetHtml = `<img src="${item.iconPath}" class="inventory-item-asset" alt="${item.label}" onerror="console.error('Failed to load image asset: ' + this.src)">`;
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
        
        // Trigger animations
        animationsToLoad.forEach(anim => {
            loadAnimationAsset(anim.id, anim.url, anim.fallback);
        });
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
                    <img src="telegram_star.png" class="donate-star-icon" alt="Stars">
                </button>
                <button class="btn-donate" onclick="initiatePayment(500)">
                    <span>500 Stars</span>
                    <img src="telegram_star.png" class="donate-star-icon" alt="Stars">
                </button>
                <button class="btn-donate" onclick="initiatePayment(1000)">
                    <span>1000 Stars</span>
                    <img src="telegram_star.png" class="donate-star-icon" alt="Stars">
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
                <img src="telegram_star.png" class="shop-buy-star" alt="Stars">
            </button>
        </div>
    `).join('');

    shopContainer.innerHTML = donateHtml + productsHtml;
}

function purchaseWithStars(itemId) {
    const product = shopProducts.find(p => p.id === itemId);
    if (!product) return;
    
    // Здесь будет вызов Telegram.WebApp.openInvoice
    console.log("Ожидание оплаты Telegram Stars для товара: " + product.name);
    
    try {
        if (window.Telegram && window.Telegram.WebApp && window.Telegram.WebApp.openInvoice) {
            window.Telegram.WebApp.openInvoice('https://t.me/invoice/booster_placeholder', function(status) {
                console.log("Статус оплаты Telegram Stars:", status);
                if (status === 'paid') {
                    // Обработка успешного платежа
                }
            });
        }
    } catch (e) {
        console.warn("Telegram openInvoice is not supported in this environment:", e);
    }

    // Имитируем успешную покупку через 800мс
    setTimeout(() => {
        if (currentStars < product.price) {
            openModalWindow("ОШИБКА", `Недостаточно ⭐️ для покупки ${product.name}!`, "ЗАКРЫТЬ", "close");
            return;
        }
        currentStars -= product.price;
        document.getElementById('stars-value').innerText = currentStars.toLocaleString('ru-RU');
        
        try {
            if (window.Telegram && window.Telegram.WebApp && window.Telegram.WebApp.HapticFeedback) {
                window.Telegram.WebApp.HapticFeedback.notificationOccurred('success');
            }
        } catch (hapticError) {}

        openModalWindow("УСПЕШНО", `Куплен бустер: ${product.name}!\nАктивировано: ${product.description}.`, "ОТЛИЧНО", "close");
    }, 800);
}

function initiatePayment(amount) {
    console.log("Запрос на покупку: " + amount + " Stars");
    
    // В реальном продакшене invoice_link генерируется на сервере с помощью Telegram Bot API (createInvoiceLink)
    // Здесь мы используем тестовый плейсхолдер ссылки для демонстрации
    const invoice_link = "https://t.me/invoice/stars_pack_" + amount;

    try {
        if (window.Telegram && window.Telegram.WebApp && window.Telegram.WebApp.openInvoice) {
            // Здесь будет вызов Telegram WebApp API для оплаты
            window.Telegram.WebApp.openInvoice(invoice_link, (status) => {
                if (status === 'paid') {
                    currentStars += amount;
                    const starsValElem = document.getElementById('stars-value');
                    if (starsValElem) {
                        starsValElem.innerText = currentStars.toLocaleString('ru-RU');
                    }
                    openModalWindow("УСПЕШНО", `Оплата прошла успешно! +${amount} Stars начислены.`, "ОТЛИЧНО", "close");
                } else {
                    openModalWindow("ОШИБКА", "Оплата отменена или не удалась.", "ЗАКРЫТЬ", "close");
                }
            });
        } else {
            // Имитируем успешное пополнение баланса в демо-режиме (вне Telegram)
            currentStars += amount;
            const starsValElem = document.getElementById('stars-value');
            if (starsValElem) {
                starsValElem.innerText = currentStars.toLocaleString('ru-RU');
            }
            openModalWindow("УСПЕШНО", `[DEMO] Оплата прошла успешно! +${amount} Stars начислены.`, "ОТЛИЧНО", "close");
        }
    } catch (e) {
        console.error("Ошибка вызова Telegram WebApp API:", e);
        openModalWindow("ОШИБКА", "Ошибка при взаимодействии с Telegram API.", "ЗАКРЫТЬ", "close");
    }
}

// ==========================================
// 👤 ЛОГИКА ПРОФИЛЯ TELEGRAM (#profile-container)
// ==========================================
function updateProfileData() {
    let name = "Anonymous Collector";
    let username = "@onyx_collector";
    let userId = "ID: 12345678";
    let avatarUrl = "onyx_mascot.png";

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
                avatarUrl = "onyx_mascot.png";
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
renderInventory();// ==========================================
// ЛОГИКА ЗАДАНИЯ "ПРИГЛАСИ ДРУГА" (tasks.js)
// ==========================================

// Инициализация при загрузке скрипта
if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initReferrals);
} else {
    initReferrals();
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
