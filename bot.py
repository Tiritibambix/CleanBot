import discord
from discord.ext import commands
import asyncio
from aiohttp import web
import json
import logging
from datetime import timedelta

# Configuration du logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


def compute_age_cutoff(max_age_value, max_age_unit):
    """Retourne le datetime limite : seuls les messages ANTÉRIEURS à ce moment
    doivent être supprimés (c.-à-d. plus vieux que l'âge demandé).

    Retourne None si aucun filtre d'âge n'est demandé (valeur absente ou <= 0),
    auquel cas la purge garde son comportement historique (par nombre seul).
    """
    try:
        value = int(max_age_value or 0)
    except (TypeError, ValueError):
        return None

    if value <= 0:
        return None

    unit = (max_age_unit or 'hours').lower()
    delta = timedelta(days=value) if unit == 'days' else timedelta(hours=value)
    return discord.utils.utcnow() - delta


async def purge_channels(token, channel_ids, max_messages=999,
                         max_age_value=0, max_age_unit='hours'):
    # Initialisation du bot
    intents = discord.Intents.default()
    intents.messages = True
    intents.message_content = True
    bot = commands.Bot(command_prefix="!", intents=intents)
    
    results = []

    # Si un âge est configuré, on ne supprime que les messages antérieurs à ce
    # moment (plus vieux que l'âge demandé). Sinon, purge par nombre uniquement.
    age_cutoff = compute_age_cutoff(max_age_value, max_age_unit)

    @bot.event
    async def on_ready():
        logger.info(f"Bot connecté comme {bot.user}")
        if age_cutoff:
            logger.info(f"Filtre d'âge actif : suppression des messages antérieurs à {age_cutoff.isoformat()}")

        for channel_id in channel_ids:
            try:
                channel_id = int(channel_id)
                channel = bot.get_channel(channel_id)
                if channel:
                    try:
                        # NB (limite Discord) : la suppression en masse ne couvre que
                        # les messages de moins de 14 jours ; au-delà, discord.py les
                        # supprime un par un (plus lent, soumis au rate-limit).
                        deleted = await channel.purge(limit=max_messages, before=age_cutoff)
                        logger.info(f"{len(deleted)} messages supprimés dans le canal {channel_id}")
                        results.append({"channel": channel_id, "status": "success", "deleted": len(deleted)})
                    except discord.errors.Forbidden:
                        logger.error(f"Accès refusé pour le canal {channel_id}")
                        # "reason" est un code stable (pas une phrase) : c'est web/app.py qui le
                        # traduit dans la langue choisie par l'utilisateur, voir translations.py
                        results.append({"channel": channel_id, "status": "error", "reason": "forbidden"})
                    except discord.errors.HTTPException as e:
                        logger.error(f"Erreur HTTP pour le canal {channel_id}: {e}")
                        results.append({"channel": channel_id, "status": "error", "reason": "http_error", "detail": str(e)})
                else:
                    logger.error(f"Canal {channel_id} introuvable")
                    results.append({"channel": channel_id, "status": "error", "reason": "not_found"})
            except ValueError:
                logger.error(f"ID de canal invalide : {channel_id}")
                results.append({"channel": channel_id, "status": "error", "reason": "invalid_id"})
        
        # Fermer le bot après la purge
        await bot.close()
    
    try:
        await bot.start(token)
    except Exception as e:
        logger.error(f"Erreur lors de la connexion du bot : {e}")
        results.append({"status": "error", "reason": "auth", "detail": str(e)})
    
    return results

async def handle_purge(request):
    try:
        config = await request.json()
        
        if not config.get('token') or not config.get('channel_ids'):
            return web.Response(text="Configuration invalide", status=400)
        
        # Créer une nouvelle tâche pour la purge
        results = await purge_channels(
            config['token'],
            config['channel_ids'],
            config.get('max_messages', 999),
            config.get('max_age_value', 0),
            config.get('max_age_unit', 'hours')
        )
        
        return web.Response(
            text=json.dumps({"status": "success", "results": results}),
            content_type='application/json'
        )
        
    except Exception as e:
        logger.error(f"Erreur lors de la purge : {e}")
        return web.Response(
            text=json.dumps({"status": "error", "message": str(e)}),
            content_type='application/json',
            status=500
        )

async def handle_health(request):
    return web.Response(text="OK")

async def run_api():
    app = web.Application()
    app.router.add_post('/purge', handle_purge)
    app.router.add_get('/health', handle_health)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, host='0.0.0.0', port=8081)
    await site.start()
    logger.info("API démarrée sur 0.0.0.0:8081")
    
    # Garder l'API en vie
    while True:
        await asyncio.sleep(3600)

if __name__ == "__main__":
    asyncio.run(run_api())
