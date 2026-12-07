// POST /anton/profile {name?, picture?}: the number's WhatsApp name and photo. `picture` is a JPEG's path on this
// machine, so the image never crosses the bridge's JSON body limit.
import { readFileSync } from 'fs';

export function registerProfile(app, { getSock }) {
  app.post('/anton/profile', async (req, res) => {
    const sock = getSock();
    if (!sock?.user) return res.status(503).json({ error: 'whatsapp' });
    const { name, picture } = req.body || {};
    try {
      if (name) await sock.updateProfileName(name);
      if (picture) await sock.updateProfilePicture(sock.user.id, readFileSync(picture));
      res.json({ ok: true });
    } catch (err) {
      res.status(500).json({ error: err.message });
    }
  });
}
