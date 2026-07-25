const fs = require('fs');
let code = fs.readFileSync('main.js', 'utf8');

const newProcessWin = `function processWin(sector) {
    const container = document.querySelector(".reactor-space.roulette-v2");
    if (container) triggerParticleExplosion(container);
    
    const imageUrl = sector.iconPath || 'default-win.png';
    
    if (sector.type === 'stars') {
        currentStars += sector.value;
        if (typeof updateStarsDisplay === 'function') updateStarsDisplay();
        openModalWindow("Вы выиграли!", "Вам начислено " + sector.label + "!", "Забрать приз", "claim_prize", imageUrl);
    } else if (sector.type === 'ticket') {
        currentStars += 10; 
        if (typeof updateStarsDisplay === 'function') updateStarsDisplay();
        openModalWindow("Вы выиграли!", "🎫 Выбили Lucky Ticket! Прокрутка компенсирована — вращайте рулетку снова!", "Забрать приз", "claim_prize", imageUrl);
    } else if (sector.type === 'nft') {
        if (typeof addToInventory === 'function') addToInventory(sector);
        openModalWindow("Вы выиграли!", "🔥 Отлично! Выигран артефакт: " + sector.label + "! Проверьте ваш инвентарь.", "Забрать приз", "claim_prize", imageUrl);
    }
}`;

code = code.replace(/function processWin\(sector\) \{[\s\S]*?\}\s*function toggleWheelMode/, newProcessWin + '\n\nfunction toggleWheelMode');

const newOpenModal = `function openModalWindow(title, desc, btnText, actionType, imageUrl = null) {
    document.getElementById('modal-title').innerText = title;
    document.getElementById('modal-desc').innerHTML = desc;
    document.getElementById('modal-btn').innerText = btnText;
    modalActionType = actionType;
    
    const modalImage = document.getElementById('modal-image');
    if (modalImage) {
        if (imageUrl) {
            modalImage.src = imageUrl;
            modalImage.classList.add('show');
            modalImage.onerror = () => { modalImage.src = 'default-win.png'; };
        } else {
            modalImage.classList.remove('show');
        }
    }
    
    document.getElementById('modal-window').classList.add('open');
}`;

code = code.replace(/function openModalWindow\(title, desc, btnText, actionType\) \{[\s\S]*?\}\s*function closeModalWindow/, newOpenModal + '\n\nfunction closeModalWindow');

fs.writeFileSync('main.js', code);
