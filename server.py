import socketio
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
import json
import asyncio
import math
import time
import random

sio = socketio.AsyncServer(async_mode='asgi', cors_allowed_origins='*')
app = FastAPI()
app.mount("/static", StaticFiles(directory="static"), name="static")
socket_app = socketio.ASGIApp(sio, app)

# --- CONFIGURATION ---
WORLD_SIZE = 2400 
TICK_RATE = 0.033
FRICTION = 0.96 
ACCELERATION = 1.5      
TURRET_SPEED = 0.15     

MAX_SHIELD = 50
SHIELD_REGEN = 0.5      
SHIELD_DRAIN = 4.0      
SHIELD_ANGLE_WIDTH = math.radians(60)

DEBRIS_FRICTION = 0.99 
MAX_DEBRIS = 200

TANKS = {
    'scout': {'hp': 100, 'size': 40, 'max_speed': 15, 'cost': 50, 'color': '#00ff00'}
}

players = {} 
bullets = [] 
walls = []
debris = [] 

# --- OUTILS PHYSIQUES ---

def lerp_angle(start, end, amount):
    diff = (end - start + math.pi) % (2 * math.pi) - math.pi
    return start + diff * amount

def check_collision_circle_rect(cx, cy, radius, rx, ry, rw, rh):
    test_x = cx; test_y = cy
    if cx < rx: test_x = rx
    elif cx > rx + rw: test_x = rx + rw
    if cy < ry: test_y = ry
    elif cy > ry + rh: test_y = ry + rh
    dist_x = cx - test_x; dist_y = cy - test_y
    return (dist_x*dist_x + dist_y*dist_y) <= (radius*radius)

def check_rect_overlap(r1, r2):
    return not (r1['x'] > r2['x'] + r2['w'] or r1['x'] + r1['w'] < r2['x'] or r1['y'] > r2['y'] + r2['h'] or r1['y'] + r1['h'] < r2['y'])

def generate_walls():
    global walls
    walls = []
    walls.append({'x': 1300, 'y': 1200, 'w': 100, 'h': 200}) 
    
    for _ in range(25): 
        rand_type = random.random()
        if rand_type < 0.4: w, h = random.randint(150, 300), random.randint(150, 300) 
        elif rand_type < 0.7: w, h = random.randint(500, 900), random.randint(40, 100)
        else: w, h = random.randint(40, 100), random.randint(500, 900)
        
        x = random.randint(0, WORLD_SIZE - w)
        y = random.randint(0, WORLD_SIZE - h)

        if 1000 < x < 1400 and 1000 < y < 1400: continue 

        new_wall = {'x': x, 'y': y, 'w': w, 'h': h}
        overlap = False
        for existing in walls:
            padded = {'x': existing['x']-10, 'y': existing['y']-10, 'w': existing['w']+20, 'h': existing['h']+20}
            if check_rect_overlap(new_wall, padded): overlap = True; break
        
        if not overlap: walls.append(new_wall)
        
    print(f"--- MONDE GÉNÉRÉ : {len(walls)} Gros Obstacles ---")

generate_walls()

def create_debris(x, y, color, size, count=1):
    global debris
    piece_size = size / 2
    for _ in range(count):
        debris.append({
            'x': x + random.uniform(-10, 10), 'y': y + random.uniform(-10, 10),
            'size': piece_size, 'color': color,
            'angle': random.random() * 6.28,
            'vx': random.uniform(-8, 8) * 2, 'vy': random.uniform(-8, 8) * 2,
            'v_angle': random.uniform(-0.08, 0.08)
        })
    if len(debris) > 200: debris[:] = debris[-200:]

# --- BOUCLE DE JEU ---

async def game_loop():
    while True:
        await asyncio.sleep(TICK_RATE)
        current_time = time.time()
        
        # 1. DÉBRIS
        for d in debris:
            d['x'] += d['vx']; d['y'] += d['vy']; d['angle'] += d['v_angle']
            d['vx'] *= DEBRIS_FRICTION; d['vy'] *= DEBRIS_FRICTION; d['v_angle'] *= 0.95
            
            radius = d['size'] / 2
            for w in walls:
                if check_collision_circle_rect(d['x'], d['y'], radius, w['x'], w['y'], w['w'], w['h']):
                    d['vx'] *= -0.8; d['vy'] *= -0.8; d['x'] += d['vx']*2; d['y'] += d['vy']*2; break
            
            if d['x'] < 0 or d['x'] > WORLD_SIZE: d['vx'] *= -1; d['x'] = max(0, min(WORLD_SIZE, d['x']))
            if d['y'] < 0 or d['y'] > WORLD_SIZE: d['vy'] *= -1; d['y'] = max(0, min(WORLD_SIZE, d['y']))

        # 2. JOUEURS
        for pid, p in players.items():
            # Gestion Energie/Vie/Flash (inchangée)
            drain = 0
            if p['shield_active']: drain += SHIELD_DRAIN
            if p['speed_active']: drain += SHIELD_DRAIN
            if drain > 0 and p['shield_hp'] > 0:
                 p['shield_hp'] -= drain * TICK_RATE
                 if p['shield_hp'] <= 0: p['shield_active'] = False; p['speed_active'] = False
            elif drain == 0 and p['shield_hp'] < MAX_SHIELD:
                p['shield_hp'] += SHIELD_REGEN * TICK_RATE
            
            if p['hp'] < p['max_hp'] and p['hp'] > 0:
                p['hp'] = min(p['max_hp'], p['hp'] + (p['max_hp']*0.005*TICK_RATE))
                if p['hp'] > p['last_debris_hp'] + 30: p['last_debris_hp'] = p['hp']
            if p['hit_flash'] > 0: p['hit_flash'] -= TICK_RATE

            p['turret_angle'] = lerp_angle(p['turret_angle'], p['target_angle'], TURRET_SPEED)
            if p['inputs']['up']: p['vy'] -= ACCELERATION
            if p['inputs']['down']: p['vy'] += ACCELERATION
            if p['inputs']['left']: p['vx'] -= ACCELERATION
            if p['inputs']['right']: p['vx'] += ACCELERATION
            p['vx'] *= FRICTION; p['vy'] *= FRICTION
            
            current_max = p['max_speed'] * 2 if p['speed_active'] else p['max_speed']
            speed = math.sqrt(p['vx']**2 + p['vy']**2)
            if speed > current_max:
                ratio = current_max / speed; p['vx'] *= ratio; p['vy'] *= ratio

            # Collision Tank/Mur (Axes Séparés)
            tank_radius = p['size'] / 2
            bounce_factor = -0.5

            next_x = p['x'] + p['vx']; hit_x = False
            for w in walls:
                if check_collision_circle_rect(next_x, p['y'], tank_radius, w['x'], w['y'], w['w'], w['h']):
                    hit_x = True; p['vx'] *= bounce_factor; break
            if not hit_x: p['x'] = max(0, min(WORLD_SIZE, next_x))

            next_y = p['y'] + p['vy']; hit_y = False
            for w in walls:
                if check_collision_circle_rect(p['x'], next_y, tank_radius, w['x'], w['y'], w['w'], w['h']):
                    hit_y = True; p['vy'] *= bounce_factor; break
            if not hit_y: p['y'] = max(0, min(WORLD_SIZE, next_y))

            # Interaction Débris
            for d in debris:
                dx = d['x'] - p['x']; dy = d['y'] - p['y']; dist = math.sqrt(dx*dx + dy*dy)
                if dist < (p['size']/2 + d['size']/2):
                    nx = dx / dist; ny = dy / dist; push = 2.0
                    d['vx'] += nx * push + p['vx']*0.5; d['vy'] += ny * push + p['vy']*0.5
                    d['v_angle'] += random.uniform(-0.02, 0.02)
                    p['vx'] *= 0.95; p['vy'] *= 0.95

        # 3. BALLES
        to_remove = []
        for b in bullets:
            prev_x = b['x']; prev_y = b['y']
            b['x'] += b['vx']; b['y'] += b['vy']; b['dist'] += math.sqrt(b['vx']**2 + b['vy']**2)

            hit_wall = False
            for w in walls:
                if check_collision_circle_rect(b['x'], b['y'], 5, w['x'], w['y'], w['w'], w['h']):
                    if b['ricochet']:
                        if prev_x < w['x'] or prev_x > w['x'] + w['w']: b['vx'] *= -1
                        else: b['vy'] *= -1
                        b['x'] = prev_x + b['vx']; b['y'] = prev_y + b['vy']
                    else: to_remove.append(b)
                    hit_wall = True; break
            
            if hit_wall: continue

            for d in debris:
                dx = b['x'] - d['x']; dy = b['y'] - d['y']; dist = math.sqrt(dx*dx + dy*dy)
                if dist < d['size'] / 1.5:
                    d['vx'] += b['vx'] * 0.2; d['vy'] += b['vy'] * 0.2; d['v_angle'] += 0.05
                    if not b['ricochet']: to_remove.append(b)
                    else: b['vx'] *= -1; b['vy'] *= -1
                    break
            if b in to_remove: continue

            for pid, p in players.items():
                if b['owner'] == pid and (current_time - b['created_at']) < 0.2: continue 
                dx = b['x'] - p['x']; dy = b['y'] - p['y']; dist = math.sqrt(dx*dx + dy*dy)

                if p['shield_active'] and p['shield_hp'] > 0:
                    if 80 < dist < 120:
                        angle_b = math.atan2(dy, dx)
                        diff = (angle_b - p['turret_angle'] + math.pi) % (2 * math.pi) - math.pi
                        if abs(diff) < SHIELD_ANGLE_WIDTH / 2:
                            p['shield_hp'] -= 2
                            nx = dx / dist; ny = dy / dist
                            dot = b['vx'] * nx + b['vy'] * ny
                            b['vx'] = b['vx'] - 2 * dot * nx; b['vy'] = b['vy'] - 2 * dot * ny
                            b['x'] += b['vx'] * 2; b['y'] += b['vy'] * 2
                            continue 

                if dist < p['size'] / 2:
                    p['hp'] -= 10; p['hit_flash'] = 0.15; to_remove.append(b)
                    if p['hp'] <= p['last_debris_hp'] - 30:
                        create_debris(p['x'], p['y'], p['color'], p['size'], count=1); p['last_debris_hp'] -= 30 
                    if p['hp'] <= 0:
                        create_debris(p['x'], p['y'], p['color'], p['size'], count=4)
                        p['hp'] = p['max_hp']; p['x'] = random.randint(1000, 1400); p['y'] = random.randint(1000, 1400); p['shield_hp'] = MAX_SHIELD
                        p['last_debris_hp'] = p['max_hp']
                    break
            if b['dist'] > 4000: to_remove.append(b)

        for b in to_remove:
            if b in bullets: bullets.remove(b)

        await sio.emit('game_state', {'players': players, 'bullets': bullets, 'debris': debris})

@sio.event
async def connect(sid, environ):
    players[sid] = {
        'x': 1200, 'y': 1200, 'vx': 0, 'vy': 0, 
        'turret_angle': 0, 'target_angle': 0,
        'inputs': {'up':False, 'down':False, 'left':False, 'right':False},
        'clicks': 0, 'type': 'scout', 'name': "Guest", 'color': '#333',
        'hp': 100, 'max_hp': 100, 'size': 40, 'max_speed': 15,
        'shield_active': False, 'shield_hp': MAX_SHIELD,
        'speed_active': False, 'ricochet_mode': False, 'hit_flash': 0,
        'last_debris_hp': 100
    }
    await sio.emit('init_walls', walls, to=sid)
    await sio.emit('init_player', players[sid], to=sid)

@sio.event
async def disconnect(sid):
    if sid in players: del players[sid]

@sio.event
async def update_input(sid, data):
    if sid in players: players[sid]['inputs'] = data; players[sid]['target_angle'] = data['angle']

@sio.event
async def click_space(sid):
    if sid in players: players[sid]['clicks'] += 1

@sio.event
async def toggle_shield(sid):
    if sid in players: players[sid]['shield_active'] = not players[sid]['shield_active']

@sio.event
async def toggle_speed(sid):
    if sid in players: players[sid]['speed_active'] = not players[sid]['speed_active']

@sio.event
async def buy_tank(sid, type_name):
    if sid in players:
        p = players[sid]
        if p['type'] == type_name and type_name == 'scout': p['ricochet_mode'] = not p['ricochet_mode']; return
        model = TANKS.get(type_name)
        if model and p['clicks'] >= model['cost']:
            p['type'] = type_name; p['size'] = model['size']; p['max_hp'] = model['hp']; p['hp'] = model['hp']
            p['max_speed'] = model['max_speed']; p['clicks'] -= model['cost']
            p['ricochet_mode'] = False; p['shield_active'] = False; p['speed_active'] = False
            p['last_debris_hp'] = p['max_hp'] 
            await sio.emit('upgrade_success', p, to=sid)

@sio.event
async def shoot(sid):
    if sid in players:
        p = players[sid]
        is_ricochet = False
        if p['type'] == 'scout' and p['ricochet_mode']:
            if p['clicks'] > 0: is_ricochet = True; p['clicks'] -= 1
            else: is_ricochet = False 
        
        angle = p['turret_angle']
        spawn_dist = p['size'] + 5 
        spawn_x = p['x'] + math.cos(angle) * spawn_dist
        spawn_y = p['y'] + math.sin(angle) * spawn_dist
        bullets.append({
            'x': spawn_x, 'y': spawn_y,
            'vx': math.cos(angle) * 25, 'vy': math.sin(angle) * 25,
            'owner': sid, 'dist': 0, 'ricochet': is_ricochet, 'created_at': time.time()
        })

@sio.event
async def set_details(sid, data):
    if sid in players: players[sid]['name'] = data['name']; players[sid]['color'] = data['color']

@app.on_event("startup")
async def startup():
    asyncio.create_task(game_loop())