const fs = require('fs');
let content = fs.readFileSync('main.js', 'utf8');

const targetStr = `    const price = WHEEL_MODES[currentMode].price;
    if (currentStars < price) {
        openModalWindow("ОШИБКА", "Недостаточно ⭐️ для запуска рулетки!", "ЗАКРЫТЬ", "close");
        return;
    }
    
    currentStars -= price;
    document.getElementById('stars-value').innerText = currentStars.toLocaleString('ru-RU');`;

const replacement = `    let price = 150;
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

content = content.replace(targetStr, replacement);
fs.writeFileSync('main.js', content, 'utf8');
