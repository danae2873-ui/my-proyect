#!/usr/bin/env python3
# Cambios generados por CodeRabbit, basados en el archivo proporcionado por el usuario.
"""Asistente de encuestas ySense. Ejecuta --help para ver las opciones.

Instalación: python -m pip install playwright
             python -m playwright install chromium
La primera ejecución requiere una terminal y un navegador visible.
"""
from __future__ import annotations

import argparse
import asyncio
import copy
import json
import logging
import re
import sys
import time
import unicodedata
from datetime import date, datetime
from pathlib import Path

BASE = Path.home() / ".ysense_bot"
CONFIG_PATH = BASE / "config.json"
PROFILE = BASE / "profile"
LOG_DIR = BASE / "logs"
ANSWERS_PATH = BASE / "respuestas_guardadas.json"
STATE_PATH = BASE / "state.json"
SURVEYS_URL = "https://www.ysense.com/surveys"
DEFAULT_CONFIG = {
    "url": SURVEYS_URL,
    "profile": {},
    "behavior": {"ask_when_unsure": True, "min_delay": 1.0, "max_delay": 3.0,
                 "max_surveys": 20, "max_minutes": 120},
}
CARD_SELECTOR = ", ".join([
    '#survey-list-body a.survey-link:not(.disabled):not(.started)',
    '#survey-list-body tr.survey-link:not(.disabled):not(.started)',
    '#followupSurveysContainer a.survey-link:not(.disabled):not(.started)',
    'a.survey-link:not(.disabled):not(.started)',
    'a[href*="survey-click"]:not(.disabled):not(.started)',
])
CAPTCHA_SELECTOR = ", ".join([
    "iframe[src*='recaptcha']", "iframe[src*='hcaptcha']",
    "iframe[src*='challenges.cloudflare.com']", "iframe[src*='geetest']",
    ".g-recaptcha", ".h-captcha", "#captchaFrame",
])
log = logging.getLogger('ysense_bot')


def setup_logging():
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s',
                        handlers=[logging.StreamHandler(sys.stdout),
                                  logging.FileHandler(LOG_DIR / 'bot.log', encoding='utf-8')])


def load_config():
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    if CONFIG_PATH.exists():
        try:
            saved = json.loads(CONFIG_PATH.read_text(encoding='utf-8'))
            if not isinstance(saved, dict):
                raise ValueError('configuración no es un objeto')
            cfg['profile'].update(saved.get('profile', {}))
            cfg['behavior'].update(saved.get('behavior', {}))
            # El archivo original guardaba la portada por defecto, no la lista.
            saved_url = saved.get('url', '')
            if saved_url and saved_url.rstrip('/') != 'https://www.ysense.com':
                cfg['url'] = saved_url
        except (ValueError, TypeError, OSError) as exc:
            raise ValueError(f'No se pudo leer {CONFIG_PATH}: {exc}') from exc
    return cfg


def save_config(cfg):
    BASE.mkdir(parents=True, exist_ok=True)
    CONFIG_PATH.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding='utf-8')


def wizard(cfg):
    print('\nIntroduce solo datos verdaderos. Deja vacío lo que no quieras guardar.')
    print('Una fecha de nacimiento en formato AAAA-MM-DD permite calcular la edad actual.')
    fields = [('nombre', 'Nombre'), ('email', 'Correo'), ('fecha_nacimiento', 'Fecha de nacimiento'),
              ('genero', 'Género'), ('estado', 'Estado o provincia'), ('ciudad', 'Ciudad'),
              ('cp', 'Código postal'), ('ingreso_mensual', 'Ingreso mensual'),
              ('educacion', 'Educación'), ('empleo', 'Situación laboral'),
              ('estado_civil', 'Estado civil'), ('hijos', 'Número de hijos'),
              ('hogar_personas', 'Personas en el hogar'), ('vivienda', 'Tipo de vivienda'),
              ('auto', '¿Tienes auto? (Sí/No)'), ('fuma', '¿Fumas? (Sí/No)'),
              ('ocupacion', 'Ocupación'), ('industria', 'Industria'), ('idiomas', 'Idioma principal')]
    for key, label in fields:
        previous = str(cfg['profile'].get(key, ''))
        raw = input(f'{label} [{previous}]: ').strip()
        if raw:
            cfg['profile'][key] = raw
    birth = str(cfg['profile'].get('fecha_nacimiento', '')).strip()
    if birth:
        try:
            dob = date.fromisoformat(birth)
            if dob > date.today():
                raise ValueError('fecha futura')
        except ValueError as exc:
            raise ValueError('Fecha inválida; usa AAAA-MM-DD y una fecha real.') from exc
    cfg['profile_confirmed'] = True
    save_config(cfg)
    print(f'Configuración guardada en {CONFIG_PATH}')


def normalize(value):
    text = unicodedata.normalize('NFKD', str(value or '').casefold())
    text = ''.join(c for c in text if not unicodedata.combining(c))
    return re.sub(r'\s+', ' ', re.sub(r'[^\w]+', ' ', text)).strip()


# Preguntas explícitas; evita reconocer palabras cortas dentro de otras palabras.
PROFILE_PATTERNS = {
    'fecha_nacimiento': r'\b(fecha de nacimiento|date of birth|birth date|birthday)\b',
    'dia_nacimiento': r'\b(dia de nacimiento|birth day)\b',
    'mes_nacimiento': r'\b(mes de nacimiento|birth month)\b',
    'anio_nacimiento': r'\b(ano de nacimiento|birth year|year of birth)\b',
    'edad': r'\b(edad|age)\b',
    'genero': r'\b(genero|sexo|gender|sex)\b',
    'estado_civil': r'\b(estado civil|marital status)\b',
    'cp': r'\b(codigo postal|postal code|zip code)\b',
    'ciudad': r'\b(ciudad|municipio|city)\b',
    'estado': r'\b(estado|provincia|state|province)\b',
    'email': r'\b(correo electronico|correo|email|e mail)\b',
    'nombre': r'\b(nombre completo|full name)\b',
    'educacion': r'\b(educacion|escolaridad|education)\b',
    'empleo': r'\b(situacion laboral|empleo|employment status)\b',
    'hijos': r'\b(numero de hijos|cuantos hijos|how many children)\b',
    'hogar_personas': r'\b(personas en (?:el|su|tu) hogar|household size)\b',
    'ingreso_mensual': r'\b(ingreso mensual|ingresos mensuales|salario mensual|sueldo mensual|monthly income|monthly salary)\b',
    'vivienda': r'\b(tipo de vivienda|tipo de casa|home ownership|housing status)\b',
    'auto': r'\b(tiene (?:un |una )?(?:automovil|auto|coche|vehiculo)|automovil propio|auto propio|do you own a car)\b',
    'fuma': r'\b(usted fuma|tu fumas|do you smoke|smoking status|fuma usted)\b',
    'ocupacion': r'\b(cual es su ocupacion|cual es tu ocupacion|your occupation)\b',
    'industria': r'\b(industria en la que trabaja|industria en la que trabajas|your industry)\b',
    'idiomas': r'\b(que idioma habla|que idioma hablas|your primary language)\b',
}


def profile_answer(question, profile):
    q = normalize(question)
    # No aplicar el perfil propio a preguntas sobre otras personas o temas.
    if re.search(r'\b(hijo|hijos|children|child|pareja|conyuge|spouse|padre|madre|parent|pelicula|peliculas|movie|movies)\b', q) and not re.search(PROFILE_PATTERNS['hijos'], q):
        return None
    hits = [key for key, pattern in PROFILE_PATTERNS.items() if re.search(pattern, q)]
    # "estado civil" también contiene "estado"; preferimos el patrón completo.
    if 'estado_civil' in hits and 'estado' in hits:
        hits.remove('estado')
    if len(hits) != 1:
        return None
    key = hits[0]
    if key == 'hijos' and re.search(r'\b(menores|mayores|under|over|aged|anos|years|viven|live)\b', q):
        return None
    if key in ('dia_nacimiento', 'mes_nacimiento', 'anio_nacimiento'):
        try:
            birth = date.fromisoformat(str(profile.get('fecha_nacimiento', '')))
            return str({'dia_nacimiento': birth.day, 'mes_nacimiento': birth.month, 'anio_nacimiento': birth.year}[key])
        except ValueError:
            return None
    if key == 'edad' and profile.get('fecha_nacimiento'):
        try:
            dob = date.fromisoformat(str(profile['fecha_nacimiento']))
            today = date.today()
            if dob <= today:
                return str(today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day)))
        except ValueError:
            return None
    value = profile.get(key)
    if isinstance(value, list):
        value = value[0] if len(value) == 1 else None
    return str(value).strip() if value not in (None, '') else None


def choose_option(value, choices):
    """Solo acepta una coincidencia exacta o un rango inequívoco."""
    if value is None:
        return None
    aliases = {'si': 'yes', 'yes': 'yes', 'no': 'no',
               'hombre': 'male', 'masculino': 'male', 'male': 'male',
               'mujer': 'female', 'femenino': 'female', 'female': 'female'}
    def equivalent(text):
        text = normalize(text)
        return aliases.get(text, text)
    v = equivalent(value)
    exact = [i for i, choice in enumerate(choices) if equivalent(choice) == v]
    if len(exact) == 1:
        return exact[0]
    # Entiende rangos con separadores de miles, sin tratar 32 como 132.
    def number_range(text):
        raw = str(text).casefold()
        if not re.search(r'(?:[0-9]\s*[-–—]\s*[0-9]|\b(?:a|al|to|hasta)\b)', raw):
            return None
        values = re.findall(r'\d[\d,.]*', raw)
        if len(values) != 2 or any(not re.fullmatch(r'(?:\d+|\d{1,3}(?:[,.]\d{3})+)', n) for n in values):
            return None
        return tuple(int(re.sub(r'[,.]', '', n)) for n in values)
    value_range = number_range(value)
    if value_range is None and re.fullmatch(r'\d{1,8}', v):
        value_range = (int(v), int(v))
    if value_range is None:
        return None
    matches = []
    for i, choice in enumerate(choices):
        bounds = number_range(choice)
        if bounds and bounds[0] <= value_range[0] <= value_range[1] <= bounds[1]:
            matches.append(i)
    return matches[0] if len(matches) == 1 else None


def load_answers(strict=False):
    try:
        data = json.loads(ANSWERS_PATH.read_text(encoding='utf-8'))
        items = data.get('items', []) if isinstance(data, dict) else data
        if not isinstance(items, list):
            raise ValueError('la memoria no contiene una lista de respuestas')
        return [x for x in items if isinstance(x, dict)]
    except FileNotFoundError:
        return []
    except (ValueError, OSError) as exc:
        log.warning('No se pudo leer la memoria de respuestas: %s', exc)
        if strict:
            raise
        return []


def confirmed_answer(question, kind, choices):
    # Solo usar respuestas que esta versión recibió explícitamente de la persona.
    # Las entradas antiguas mezclan respuestas manuales con conjeturas automáticas.
    expected = sorted(normalize(x) for x in choices)
    for item in reversed(load_answers()):
        if (item.get('confirmed_by_user') is True and item.get('type') == kind
                and normalize(item.get('question', '')) == normalize(question)
                and sorted(normalize(x) for x in item.get('choices', [])) == expected):
            return item.get('answer')
    return None


def remember_answer(question, answer, kind, choices):
    try:
        items = load_answers(strict=True)
        items.append({'question': question, 'norm': normalize(question), 'answer': answer,
                      'type': kind, 'choices': choices, 'confirmed_by_user': True,
                      'ts': datetime.now().isoformat(), 'usos': 1})
        BASE.mkdir(parents=True, exist_ok=True)
        temp = ANSWERS_PATH.with_suffix('.tmp')
        temp.write_text(json.dumps({'version': 2, 'items': items}, ensure_ascii=False, indent=2), encoding='utf-8')
        temp.replace(ANSWERS_PATH)
    except (OSError, ValueError) as exc:
        log.warning('No se pudo guardar la respuesta confirmada: %s', exc)


def record_result(title, result):
    try:
        try:
            state = json.loads(STATE_PATH.read_text(encoding='utf-8'))
            if not isinstance(state, dict):
                raise ValueError('el estado no es un objeto')
        except FileNotFoundError:
            state = {'started': datetime.now().isoformat(), 'surveys': [],
                     'completed': 0, 'disqualified': 0, 'earnings': 0.0}
        code = ('completed' if result.startswith('completada') else
                'disqualified' if result == 'no calificada' else 'incomplete')
        state.setdefault('surveys', []).append({'ts': datetime.now().isoformat(),
            'title': title[:120], 'result': code, 'amount': 0.0})
        if code in ('completed', 'disqualified'):
            state[code] = state.get(code, 0) + 1
        BASE.mkdir(parents=True, exist_ok=True)
        temp = STATE_PATH.with_suffix('.tmp')
        temp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding='utf-8')
        temp.replace(STATE_PATH)
    except (OSError, ValueError, TypeError) as exc:
        log.warning('No se pudo guardar el resultado: %s', exc)


async def ask(prompt):
    return await asyncio.to_thread(input, prompt)


async def visible_frames(page):
    frames = []
    for frame in page.frames:
        try:
            if frame == page.main_frame or await (await frame.frame_element()).is_visible():
                frames.append(frame)
        except Exception:
            continue
    return frames


async def wait_for_cards(page, seconds=25):
    """Espera tarjetas renderizadas por JS en la página y marcos visibles."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if await find_cards(page, set()):
            return True
        await asyncio.sleep(0.5)
    return False


async def login_state(page):
    try:
        return await page.evaluate('''() => {
            if (window.myPoints && window.myPoints.member && typeof window.myPoints.member.loggedIn === 'boolean')
                return window.myPoints.member.loggedIn;
            return null;
        }''')
    except Exception:
        return None


async def ensure_login(page):
    await page.goto(SURVEYS_URL, wait_until='domcontentloaded')
    try:
        await page.wait_for_function('() => window.myPoints && window.myPoints.member && typeof window.myPoints.member.loggedIn === "boolean"', timeout=10000)
    except Exception:
        pass
    state = await login_state(page)
    if state is not True:
        print('\nInicia sesión en la ventana y confirma que ves la página de encuestas.')
        await ask('Pulsa ENTER para continuar: ')
        await page.goto(SURVEYS_URL, wait_until='domcontentloaded')
        await asyncio.sleep(2)
        if await login_state(page) is False:
            raise RuntimeError('ySense sigue indicando que no hay sesión iniciada.')


async def find_cards(page, attempted):
    found, seen = [], set()
    for frame in await visible_frames(page):
        cards = frame.locator(CARD_SELECTOR)
        for i in range(await cards.count()):
            card = cards.nth(i)
            try:
                if not await card.is_visible() or await card.get_attribute('disabled') is not None or await card.get_attribute('aria-disabled') == 'true':
                    continue
                key = await card.get_attribute('data-survey_id') or await card.get_attribute('href')
                if not key:
                    link = card.locator('a[href*="survey-click"]').first
                    if await link.count():
                        key = await link.get_attribute('href')
                if not key or key in attempted or key in seen:
                    continue
                seen.add(key)
                title = re.sub(r'\s+', ' ', await card.inner_text()).strip()[:160]
                found.append((card, key, title or 'Encuesta'))
            except Exception as exc:
                log.debug('Tarjeta no disponible: %s', exc)
    return found


class SurveyDialogBlocksClick(RuntimeError):
    """La lista necesita que la persona atienda un diálogo."""


async def open_survey(context, listing, card, timeout=15):
    from playwright.async_api import TimeoutError as PlaywrightTimeout

    original_url = listing.url
    existing = set(context.pages)
    element = await card.element_handle()
    source_frame = await element.owner_frame() if element else None
    original_frame_url = source_frame.url if source_frame else None
    try:
        await card.click(timeout=10000)
    except PlaywrightTimeout as exc:
        if any('intercepts pointer events' in line and 'id="modalsContainer"' in line
               for line in str(exc).splitlines()):
            raise SurveyDialogBlocksClick() from None
        raise
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        for candidate in context.pages:
            if candidate not in existing and not candidate.is_closed():
                try:
                    await candidate.bring_to_front()
                    await candidate.wait_for_url(lambda url: str(url) != 'about:blank', timeout=15000)
                    await candidate.wait_for_load_state('domcontentloaded', timeout=15000)
                except Exception as exc:
                    raise RuntimeError('La pestaña nueva no terminó de abrir la encuesta.') from exc
                return candidate
        if listing.is_closed():
            raise RuntimeError('Se cerró la página de encuestas al abrir la encuesta.')
        if listing.url != original_url or (source_frame and source_frame.url != original_frame_url):
            await listing.bring_to_front()
            return listing
        await asyncio.sleep(.2)
    raise RuntimeError('El clic no abrió una encuesta; revisa si hay un aviso o bloqueo en pantalla.')


async def open_survey_with_dialog_help(context, listing, card, key, deadline):
    for retry in range(3):
        if listing.is_closed() or time.monotonic() >= deadline:
            return None
        try:
            return await open_survey(context, listing, card)
        except SurveyDialogBlocksClick:
            if retry == 2:
                log.warning('El aviso sigue bloqueando la encuesta. Atiéndelo y vuelve a ejecutar el script.')
                return None
            await listing.bring_to_front()
            print('\nHay un aviso de ySense encima de la lista. Léelo y atiéndelo en el navegador.')
            reply = await ask('Pulsa ENTER cuando deje de tapar la lista, o escribe salir: ')
            if reply.strip().casefold() == 'salir' or listing.is_closed() or time.monotonic() >= deadline:
                return None
            cards = await find_cards(listing, set())
            card = next((item for item, item_key, _ in cards if item_key == key), None)
            if card is None:
                log.warning('La encuesta ya no aparece tras atender el aviso. Revisa la lista y vuelve a ejecutar el script.')
                return None


async def captcha_visible(page):
    for frame in page.frames:
        try:
            loc = frame.locator(CAPTCHA_SELECTOR)
            for i in range(await loc.count()):
                if await loc.nth(i).is_visible():
                    return True
        except Exception:
            continue
    return False


# Agrega IDs locales y obtiene controles por grupo, sin guardar HTML de las encuestas.
GROUPS_JS = r'''() => {
  const visible = e => !!(e && e.getClientRects().length && getComputedStyle(e).visibility !== 'hidden');
  const clean = s => (s || '').replace(/\s+/g, ' ').trim();
  const controls = [...document.querySelectorAll('input:not([type=hidden]),textarea,select')];
  const groups = new Map(); let next = 0;
  const tag = e => { if (!e.dataset.ysenseAssistantId) e.dataset.ysenseAssistantId = 'x' + (++window.__ysenseNext || (window.__ysenseNext = 1)); return e.dataset.ysenseAssistantId; };
  for (const e of controls) {
    const type = (e.type || e.tagName).toLowerCase();
    if (e.disabled || e.readOnly || ['submit','button','reset','file','password','search'].includes(type)) continue;
    let label = e.labels && e.labels[0];
    if (!visible(e) && !visible(label)) continue;
    const root = e.closest('fieldset,[role=group],[data-question],.question,[class*=question-container],[class*=questionContainer],.form-group');
    const scope = root || e.form || document.body;
    const grouping = (type === 'radio' || type === 'checkbox') && e.name ? type + ':' + tag(scope) + ':' + e.name : tag(e);
    if (!groups.has(grouping)) {
      let q = root && root.querySelector('legend,[class*=question-title],[class*=questionTitle],.question-text,[role=heading],h1,h2,h3,h4');
      let question = clean(q && q.innerText);
      if (!question && type !== 'radio' && type !== 'checkbox') question = clean(label && label.innerText) || clean(e.getAttribute('aria-label'));
      if (!question && !root) {
        const headings = [...document.querySelectorAll('h1,h2,h3')].filter(visible);
        if (headings.length === 1) question = clean(headings[0].innerText);
      }
      groups.set(grouping, {type, question, controls: []});
    }
    let text = clean(label && label.innerText) || clean(e.getAttribute('aria-label')) || clean(e.value);
    let opts = e.tagName === 'SELECT' ? [...e.options].map(o => ({text: clean(o.textContent), value: o.value, disabled: o.disabled})) : [];
    groups.get(grouping).controls.push({id: tag(e), text, value: e.value, checked: e.checked, options: opts});
  }
  return [...groups.values()];
}'''


async def form_groups(page):
    out = []
    for frame in page.frames:
        try:
            if frame != page.main_frame and not await (await frame.frame_element()).is_visible():
                continue
            groups = await frame.evaluate(GROUPS_JS)
            out.extend((frame, group) for group in groups)
        except Exception as exc:
            log.debug('No se pudo leer un frame: %s', exc)
    return out


async def fill_group(frame, group, cfg):
    kind = group['type']
    controls = group['controls']
    question = group['question']
    if not question:
        return False
    # Si ya está respondida, no se modifica.
    if kind in ('radio', 'checkbox') and any(c['checked'] for c in controls):
        return True
    if kind not in ('radio', 'checkbox', 'select-one', 'select-multiple') and controls[0]['value']:
        return True
    value = profile_answer(question, cfg['profile']) if cfg.get('profile_confirmed') else None
    if kind == 'checkbox' or kind == 'select-multiple':
        return False  # varias selecciones requieren interpretación humana
    if kind == 'radio':
        labels = [c['text'] for c in controls]
        index = choose_option(value, labels)
        if index is None and value is None:
            index = choose_option(confirmed_answer(question, 'option', labels), labels)
        manual = False
        if index is None:
            if not cfg['behavior'].get('ask_when_unsure', True):
                return False
            print('\nPregunta:', question)
            for i, label in enumerate(labels, 1):
                print(f'  {i}. {label}')
            reply = (await ask('Número de respuesta (ENTER para responder en el navegador): ')).strip()
            if not reply.isdigit() or not 1 <= int(reply) <= len(controls):
                return False
            index = int(reply) - 1
            manual = True
        control = frame.locator(f'[data-ysense-assistant-id="{controls[index]["id"]}"]')
        try:
            await control.check(timeout=5000)
        except Exception:
            await control.evaluate('(e) => e.labels && e.labels[0] ? e.labels[0].click() : null')
        checked = await control.is_checked()
        if checked and manual:
            remember_answer(question, labels[index], 'option', labels)
        return checked
    if kind == 'select-one':
        options = [o for o in controls[0]['options'] if o['value'] and not o['disabled']]
        labels = [o['text'] for o in options]
        index = choose_option(value, labels)
        if index is None and value is None:
            index = choose_option(confirmed_answer(question, 'option', labels), labels)
        manual = False
        if index is None:
            if not cfg['behavior'].get('ask_when_unsure', True):
                return False
            print('\nPregunta:', question)
            for i, label in enumerate(labels, 1):
                print(f'  {i}. {label}')
            reply = (await ask('Número de respuesta (ENTER para responder en el navegador): ')).strip()
            if not reply.isdigit() or not 1 <= int(reply) <= len(options):
                return False
            index = int(reply) - 1
            manual = True
        control = frame.locator(f'[data-ysense-assistant-id="{controls[0]["id"]}"]')
        await control.select_option(value=options[index]['value'])
        if manual:
            remember_answer(question, labels[index], 'option', labels)
        return True
    if kind not in ('text', 'textarea', 'number', 'email', 'tel', 'date'):
        return False
    manual = False
    if value is None:
        # El texto abierto se confirma cada vez: su contexto puede cambiar.
        remembered = confirmed_answer(question, 'text', [])
        if not cfg['behavior'].get('ask_when_unsure', True):
            return False
        print('\nPregunta:', question)
        if remembered:
            print('Respuesta anterior confirmada:', remembered)
        value = (await ask('Respuesta (ENTER para responder en el navegador): ')).strip()
        manual = True
    if not value:
        return False
    control = frame.locator(f'[data-ysense-assistant-id="{controls[0]["id"]}"]')
    await control.fill(value, timeout=5000)
    if manual:
        remember_answer(question, value, 'text', [])
    return True


async def page_text(page):
    parts = []
    for frame in page.frames:
        try:
            parts.append(await frame.locator('body').inner_text(timeout=2000))
        except Exception:
            pass
    return ' '.join(parts)[:12000]


async def advance(page):
    patterns = re.compile(r'^(siguiente|continuar|next|continue|enviar|submit|comenzar|empezar|start|iniciar|finish|finalizar)\b', re.I)
    for frame in page.frames:
        buttons = frame.locator('button, input[type=submit], input[type=button], a[role=button]')
        for i in range(await buttons.count()):
            button = buttons.nth(i)
            try:
                if not await button.is_visible() or not await button.is_enabled():
                    continue
                text = (await button.inner_text() or await button.get_attribute('value') or '').strip()
                if patterns.search(text):
                    await button.click(timeout=5000)
                    return True
            except Exception:
                continue
    return False


async def survey_loop(page, cfg, deadline):
    captcha_acknowledged = False
    captcha_url = None
    for _ in range(250):
        if page.is_closed():
            return 'ventana cerrada'
        if time.monotonic() >= deadline:
            return 'tiempo agotado'
        captcha = await captcha_visible(page)
        if captcha and (not captcha_acknowledged or captcha_url != page.url):
            print('\a\nResuelve el CAPTCHA en el navegador.')
            await ask('Cuando termines, pulsa ENTER: ')
            captcha_acknowledged = True
            captcha_url = page.url
        elif not captcha:
            captcha_acknowledged = False
        text = normalize(await page_text(page))
        if any(phrase in text for phrase in ('no calificas', 'no califico', 'not qualify', 'screened out', 'no cumples los requisitos')):
            return 'no calificada'
        if any(phrase in text for phrase in ('encuesta completada', 'has completado la encuesta', 'survey complete', 'thank you for completing the survey', 'pago acreditado')):
            return 'completada (según el texto de la página)'
        groups = await form_groups(page)
        all_done = bool(groups)
        for frame, group in groups:
            try:
                if not await fill_group(frame, group, cfg):
                    all_done = False
            except Exception as exc:
                log.info('No pude rellenar un campo: %s', exc)
                all_done = False
        if not all_done:
            if groups and not cfg['behavior'].get('ask_when_unsure', True):
                return 'requiere intervención'
            print('\nHay una pantalla o pregunta que requiere tu intervención en el navegador.')
            before = (page.url, text)
            reply = (await ask('Complétala y pulsa ENTER; escribe salir para terminar: ')).strip().casefold()
            if reply == 'salir':
                return 'detenida por usuario'
            if page.is_closed():
                return 'ventana cerrada'
            after = (page.url, normalize(await page_text(page)))
            if after != before:
                await asyncio.sleep(1)
                continue
            # La persona confirmó la página manualmente; permite avanzar.
        import random
        low = max(0.2, float(cfg['behavior'].get('min_delay', 1)))
        high = max(low, float(cfg['behavior'].get('max_delay', 3)))
        await asyncio.sleep(random.uniform(low, high))
        before = (page.url, normalize(await page_text(page)))
        if not await advance(page):
            return 'no se encontró el botón de avance; continúa manualmente'
        # No repetir un envío si la página tarda o rechaza la respuesta.
        changed = False
        for _ in range(20):
            await asyncio.sleep(.5)
            if page.is_closed():
                return 'ventana cerrada'
            if (page.url, normalize(await page_text(page))) != before:
                changed = True
                break
        if not changed:
            return 'la página no avanzó; revisa si hay validaciones pendientes'
    return 'límite de pasos'


async def process_surveys(context, page, cfg):
    deadline = time.monotonic() + float(cfg['behavior']['max_minutes']) * 60
    attempted = set()
    while (len(attempted) < int(cfg['behavior']['max_surveys'])
           and not page.is_closed() and time.monotonic() < deadline):
        cards = await find_cards(page, attempted)
        if not cards:
            print('Por ahora no hay encuestas nuevas. Buscaré de nuevo en 60 segundos.')
            await asyncio.sleep(min(60, max(0, deadline - time.monotonic())))
            if page.is_closed() or time.monotonic() >= deadline:
                break
            await page.reload(wait_until='domcontentloaded')
            await wait_for_cards(page, seconds=min(25, max(0, deadline - time.monotonic())))
            continue
        card, key, title = cards[0]
        log.info('Abriendo encuesta: %s', title)
        try:
            survey = await open_survey_with_dialog_help(context, page, card, key, deadline)
        except (EOFError, KeyboardInterrupt):
            raise
        except Exception as exc:
            log.error('No se pudo abrir la encuesta (%s). Revisa la ventana de ySense.', type(exc).__name__)
            break
        if survey is None:
            break
        attempted.add(key)
        try:
            result = await survey_loop(survey, cfg, deadline)
            log.info('Resultado: %s', result)
            record_result(title, result)
            if not (result.startswith('completada') or result == 'no calificada') and not survey.is_closed():
                await survey.bring_to_front()
                await ask('Termina o revisa la encuesta en el navegador y pulsa ENTER para continuar: ')
        except Exception as exc:
            log.exception('No se pudo procesar la encuesta: %s', exc)
            break
        if len(attempted) >= int(cfg['behavior']['max_surveys']) or time.monotonic() >= deadline:
            break
        if not context.pages:
            break
        if survey is page:
            # La encuesta ocupó la pestaña de la lista o uno de sus marcos.
            page = await context.new_page()
            await page.goto(cfg['url'], wait_until='domcontentloaded')
            await wait_for_cards(page, seconds=min(25, max(0, deadline - time.monotonic())))


async def run(cfg, test=False):
    from playwright.async_api import async_playwright
    PROFILE.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as p:
        context = await p.chromium.launch_persistent_context(str(PROFILE), headless=False,
                                                              locale='es-MX', viewport={'width': 1366, 'height': 768})
        try:
            page = context.pages[0] if context.pages else await context.new_page()
            await ensure_login(page)
            # Permite URL alternativa solo después de comprobar la sesión real.
            if cfg['url'] != SURVEYS_URL:
                await page.goto(cfg['url'], wait_until='domcontentloaded')
            await wait_for_cards(page)
            cards = await find_cards(page, set())
            print(f'Encuestas detectadas: {len(cards)}')
            if test:
                for _, _, title in cards[:10]:
                    print(' -', title)
                return
            try:
                await process_surveys(context, page, cfg)
            except EOFError:
                raise
            except Exception as exc:
                log.error('Se detuvo la búsqueda (%s). Revisa la ventana de ySense.', type(exc).__name__)
            if context.pages:
                print('Terminó la búsqueda. Las pestañas quedan abiertas; cierra el navegador para salir.')
                while context.pages:
                    await asyncio.sleep(1)
        finally:
            await context.close()


def main():
    parser = argparse.ArgumentParser(description='Asistente de encuestas ySense con intervención manual cuando sea necesaria')
    parser.add_argument('--wizard', action='store_true', help='configurar y confirmar datos reales')
    parser.add_argument('--check', action='store_true', help='comprobar dependencias')
    parser.add_argument('--test', action='store_true', help='listar encuestas sin abrirlas ni responder')
    parser.add_argument('--no-ask', action='store_true', help='detener una encuesta ante una respuesta desconocida')
    parser.add_argument('--max-surveys', type=int)
    parser.add_argument('--max-minutes', type=int)
    args = parser.parse_args()
    setup_logging()
    try:
        cfg = load_config()
        if args.check:
            try:
                from playwright.sync_api import sync_playwright
                with sync_playwright() as p:
                    installed = Path(p.chromium.executable_path).exists()
                print('Playwright: OK; Chromium:', 'OK' if installed else 'FALTA')
                return 0 if installed else 1
            except ImportError:
                print('Falta Playwright. Ejecuta: python -m pip install playwright')
                return 1
        if args.wizard or not CONFIG_PATH.exists():
            wizard(cfg)
        if args.no_ask:
            cfg['behavior']['ask_when_unsure'] = False
        if args.max_surveys is not None:
            if args.max_surveys < 1: parser.error('--max-surveys debe ser positivo')
            cfg['behavior']['max_surveys'] = args.max_surveys
        if args.max_minutes is not None:
            if args.max_minutes < 1: parser.error('--max-minutes debe ser positivo')
            cfg['behavior']['max_minutes'] = args.max_minutes
        if not cfg.get('profile_confirmed') and not args.test:
            print('El perfil anterior debe revisarse antes de usarlo. Ejecuta --wizard para confirmarlo.')
        asyncio.run(run(cfg, test=args.test))
        return 0
    except ImportError:
        print('Falta Playwright. Ejecuta: python -m pip install playwright')
        print('Después: python -m playwright install chromium')
        return 1
    except (EOFError, KeyboardInterrupt):
        print('\nDetenido.')
        return 1
    except Exception as exc:
        log.exception('Error: %s', exc)
        return 1


if __name__ == '__main__':
    sys.exit(main())
