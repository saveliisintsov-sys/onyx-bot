function createExplosion(container) {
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
