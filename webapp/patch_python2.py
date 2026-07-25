import re

with open('main.js', 'r') as f:
    content = f.read()

pattern = r'function updateSpinUI\(\) \{[\s\S]*?\}'
replacement = """function updateSpinUI() {
    const spinBtn = document.getElementById('spin-btn');
    const spinTimer = document.getElementById('spin-timer');
    
    if (freeSpinAvailable) {
        spinBtn.innerHTML = 'Free Spin';
        spinTimer.style.display = 'none';
    } else {
        spinBtn.innerHTML = 'Spin (150 <img src="telegram_star.png" style="width: 18px; height: 18px; vertical-align: middle;">)';
        spinTimer.style.display = 'block';
    }
}"""

new_content, count = re.subn(pattern, replacement, content)
print(f"Replaced {count} times")

with open('main.js', 'w') as f:
    f.write(new_content)
