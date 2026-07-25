const fs = require('fs');
let code = fs.readFileSync('main.js', 'utf8');

const confettiLogic = `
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
`;

code = code.replace(/function openModalWindow[\s\S]*?classList\.add\('open'\);\s*\}/, `$&${confettiLogic}`);

// Now modify openModalWindow to call triggerConfetti and apply impulse
code = code.replace(/modalImage\.classList\.add\('show'\);/, `modalImage.classList.add('show');
            // Remove impulse to re-trigger
            modalImage.classList.remove('impulse');
            // Force reflow
            void modalImage.offsetWidth;
            modalImage.classList.add('impulse');
            
            // Add container wrapper for confetti if not exists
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
            triggerConfetti(imgContainer);`);

fs.writeFileSync('main.js', code);
