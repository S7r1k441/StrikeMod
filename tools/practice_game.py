"""Practice target for StrikeMod: a tiny 'game' with health, ammo, gold and speed.

Run it, attach StrikeMod to it, and practise scanning, or open the
"Practice Target" trainer in the Games library (it finds the values by AOB).
"""
import ctypes
import random
import tkinter as tk


class GameState(ctypes.Structure):
    _fields_ = [("magic1", ctypes.c_uint32), ("magic2", ctypes.c_uint32),
                ("health", ctypes.c_int32), ("ammo", ctypes.c_int32),
                ("gold", ctypes.c_int32), ("speed", ctypes.c_float)]


state = GameState()
# Marker the trainer's AOB pattern looks for (4D 3D 2E 1F 7C 6B 5A 49).
state.magic1 = 0x1F2E3D4C + 1
state.magic2 = 0x495A6B7B + 1
state.health, state.ammo, state.gold, state.speed = 100, 30, 0, 1.0

root = tk.Tk()
root.title("StrikeMod Practice Target")
root.configure(bg="#14161d")
root.geometry("340x300")
lbl = tk.Label(root, font=("Segoe UI", 14), fg="#eceef3", bg="#14161d", justify="left")
lbl.pack(pady=14)


def refresh():
    lbl.config(text=f"Health: {state.health}\nAmmo: {state.ammo}\nGold: {state.gold}\n"
                    f"Speed: {state.speed:.2f}")
    root.after(100, refresh)


def hurt():
    state.health = max(0, state.health - random.randint(5, 15))


def shoot():
    state.ammo = max(0, state.ammo - 1)


def reload():
    state.ammo = 30


def earn():
    state.gold += random.randint(10, 50)


for text, fn in (("Take damage", hurt), ("Shoot", shoot), ("Reload", reload), ("Earn gold", earn)):
    tk.Button(root, text=text, command=fn, width=16, bg="#ff3b4f", fg="white", relief="flat",
              activebackground="#ff5a4a").pack(pady=3)

refresh()
root.mainloop()
