# Active ragdolls

The optional Movement setting blends the game's hit animations with a simulated body. The game still owns the fighter's position, damage, stun, recovery and collision with the arena. The solver can request a fall or a short horizontal impulse when the fighter has ground contact and an interruptible action. Online play and lobby practice never start it.

The two entry points share one simulation. Native calls `ActiveRagdollStep` once before drawing the battle and restores the original joint matrices after the last view. The PCSX2 launcher calls `ActiveRagdollEE` with a copy of the previous frame. The guest checks the current actor, model, action, animation, distance and reply stamp before using the result. No reply means the normal animation runs. A new match or rewind resets the solver.

## Rebuild

Use x64 Python with the MuJoCo 3.3.7 package, or pass `--mujoco` pointing to its unpacked `mujoco` directory. The header and shared library must be from the same version. No Python package is required by the player.

From this directory run `python build.py` in an x64 Visual Studio developer shell on Windows, or `python3 build.py` with a C++20 g++ toolchain on Linux. Each build writes a pair of libraries into `windows/` or `linux/`. Build both platforms when packaging the universal player payload. For local play copy the platform directory into the appropriate game's `physics/` folder next to `tools/`. The installer and updater include the two files for the player's operating system and the notices in `licenses/`.

Run `python -m unittest test_active_ragdolls` from each tools directory. Keep `game/iface.h`, `game/pcsx2.inc` and `tools/active_ragdolls.py` in sync if the packet layout changes.
