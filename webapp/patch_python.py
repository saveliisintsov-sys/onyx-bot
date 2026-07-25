import re

with open('main.js', 'r') as f:
    content = f.read()

pattern = r'const price = WHEEL_MODES\[currentMode\]\.price;\s*if \(currentStars < price\) \{\s*openModalWindow\("ОШИБКА", "Недостаточно ⭐️ для запуска рулетки!", "ЗАКРЫТЬ", "close"\);\s*return;\s*\}\s*currentStars -= price;\s*document\.getElementById\(\'stars-value\'\)\.innerText = currentStars\.toLocaleString\(\'ru-RU\'\);'

replacement = """let price = 150;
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
    }"""

new_content, count = re.subn(pattern, replacement, content)
print(f"Replaced {count} times")

with open('main.js', 'w') as f:
    f.write(new_content)
