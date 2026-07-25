const fs = require('fs');

let content = fs.readFileSync('main.js', 'utf8');

// Add state variables
const stateVars = `
let freeSpinAvailable = localStorage.getItem('onyx_free_spin_available') !== 'false';
let nextFreeSpinTime = parseInt(localStorage.getItem('onyx_next_free_spin')) || 0;

function updateSpinUI() {
    const spinBtn = document.getElementById('spin-btn');
    const spinTimer = document.getElementById('spin-timer');
    
    if (freeSpinAvailable) {
        spinBtn.innerHTML = 'Free Spin';
        spinTimer.style.display = 'none';
    } else {
        spinBtn.innerHTML = 'Spin (150 <img src="telegram_star.png" style="width: 16px; height: 16px; margin-left: 2px;">)';
        spinTimer.style.display = 'block';
    }
}

function updateTimer() {
    if (freeSpinAvailable) return;
    
    const now = Date.now();
    const timeLeft = nextFreeSpinTime - now;
    
    if (timeLeft <= 0) {
        freeSpinAvailable = true;
        localStorage.setItem('onyx_free_spin_available', 'true');
        updateSpinUI();
    } else {
        const hours = Math.floor(timeLeft / (1000 * 60 * 60));
        const minutes = Math.floor((timeLeft % (1000 * 60 * 60)) / (1000 * 60));
        const seconds = Math.floor((timeLeft % (1000 * 60)) / 1000);
        
        document.getElementById('spin-timer').innerText = 
            String(hours).padStart(2, '0') + ':' + 
            String(minutes).padStart(2, '0') + ':' + 
            String(seconds).padStart(2, '0');
    }
}

setInterval(updateTimer, 1000);

document.addEventListener('DOMContentLoaded', () => {
    updateSpinUI();
    updateTimer();
});
`;

content = content.replace('let isSubscribed = false;', 'let isSubscribed = false;' + stateVars);

// Update startReactor function
const startReactorRegex = /function startReactor\(\) \{[\s\S]*?currentStars -= price;\n    document\.getElementById\('stars-value'\)\.innerText = currentStars\.toLocaleString\('ru-RU'\);/m;

const newStartReactor = `function startReactor() {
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
    
    let price = 150; // New dynamic logic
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
    }`;

content = content.replace(startReactorRegex, newStartReactor);

fs.writeFileSync('main.js', content, 'utf8');
