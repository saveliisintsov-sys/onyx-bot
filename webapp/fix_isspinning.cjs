const fs = require('fs');
let code = fs.readFileSync('main.js', 'utf8');

code = code.replace(/if \(typeof updateTrack === 'function'\) \{\s*updateTrack\(currentTrackPosition\);\s*\}\s*if \(typeof isSpinning !== 'undefined'\) \{\s*isSpinning = false;\s*\}/g, `if (typeof isSpinning !== 'undefined') { isSpinning = false; }
            if (typeof updateTrack === 'function') { updateTrack(currentTrackPosition); }`);

fs.writeFileSync('main.js', code);
