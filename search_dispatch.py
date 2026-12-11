"""Wake the existing desktop chat for a user-started browser search."""
import re
import shutil
import subprocess
from pathlib import Path

from core import now, put, setting
from gallery import PHOTO_LIMIT
import search_progress
from search_profile import criteria
from service_limits import BROWSER_GUIDANCE


def dispatch(app, run, chat):
    with app.db("work") as db:
        if setting(db,"run_id")!=run or setting(db,"paused")=="1":return
        profile=criteria(db,for_run=True)
    areas=", ".join(profile["areas"])
    housing_labels={"villa":"вилла целиком","house":"отдельный дом или таунхаус в комплексе",
                    "room":"комната в общей вилле","apartment":"отдельная квартира"}
    housing=", ".join(housing_labels[k] for k in profile["housing"])
    bedrooms=", ".join(profile["bedrooms"])
    queries={"villa":"villa","house":"house","room":"private room","apartment":"apartment"}
    keywords=", ".join(queries[k] for k in profile["housing"])
    prompt=(f'Панель вилл: начат прогон {run}. Это запрос с кнопки «Найти новые объявления». '
            f'В каталоге villa-pipeline выполни python3 -B direct_search.py {run} status. '
            'Если прогон остановлен, сменился или уже завершён, заверши эту задачу без нового запуска. '
            'Обязательны два источника во встроенном браузере: Facebook Marketplace и мини-приложение '
            f'HitHouse App в Telegram (@HitHouseApp). Выбранные районы: {areas}. '
            'Красный контур применяется там, где район ищется по Seseh или Pererenan. Дополнительно выбранные соседние районы проверяй по их названию и пину. '
            f'Публикации оригинала с {profile["published_from"]} включительно, заезд с сегодняшнего дня по {profile["move_in_by"]} включительно. '
            'Сохраняй партии из добавленных групп в ходе прогона, оставь часть общего лимита для их оригиналов. Начни с direct_search.py RUN source HitHouse. Проверь ленты Monthly и Yearly от новых к старым до указанной даты включительно. '
            'Проверяй Posted отдельно от даты дайджеста. Публикации старше границы, с неизвестной датой оригинала или датой в будущем пропускай до загрузки фотографий. '
            'Если есть общая лента за все сроки, можно проверить её за этот период. Годовую выдачу смотри без месячного ограничения цены. '
            f'Подходящие типы жилья: {housing}. Количество сдаваемых спален: {bedrooms}. '
            f'Потолок месячной ставки {profile["monthly_idr"]} IDR. Отбери все соответствующие объявления, включая без цены с фото. '
            'Передавай точный тип жилья в housing_type (villa, house, room или apartment). '
            'На обоих источниках годовой или только долгий договор сам по себе подходит для второй очереди. '
            'Для таких объявлений передавай lease_term=yearly или long и monthly_idr=null. В annual_idr пиши только явно указанную цену за год. '
            'Если отдельно предлагается короткая помесячная аренда, передай lease_term=monthly и её ставку. Проверяй описание автора. '
            'Передавай monthly_extras_idr, только если известна полная сумма обязательных ежемесячных доплат. Для явно указанной цены со всеми расходами передавай 0. Депозит и разовые расходы оставь в описании. '
            'Годовую цену и месячный платёж по годовому контракту не считай помесячной ставкой. Остальные фильтры применяй как обычно. '
            'По каждой новой карточке открой её публичную ссылку HitHouse, возьми Posted, Original post, '
            f'до {PHOTO_LIMIT} разных фотографий через pageAssets и сохрани небольшими партиями прямо из браузера через '
            f'http://127.0.0.1:8766/hit-import.html?run={run} или direct_search.py RUN hit-import (JSON). '
            'Формат {scanned,items:[{listing,url,area,title,beds,housing_type,monthly_idr,annual_idr,lease_term,published_on,feed_day,note,manifest,photo_count}]}. '
            'Для дневной статистики добавляй seen:[...] со ссылками на все фактически видимые карточки ленты в периоде, включая пропущенные. Можно передавать отдельной партией с items:[]. '
            'listing — публичная карточка HitHouse, url — оригинальная публикация Facebook, '
            'feed_day — дата ленты, published_on — дата публикации, YYYY-MM-DD. Поле seller_telegram заполняй личной ссылкой https://t.me/username только если в оригинале указан Telegram как единственный способ связи. Сверь, что это личный профиль автора. Сохрани разные ссылки '
            'на подтверждённый дубль через same_as (url существующей виллы). Текст HitHouse сохрани в note. Если доступен текст самого автора в оригинале, сохрани его отдельно в author_description. Для фото, которые сайт временно не отдаёт, сохрани фактически видимые в галерее photo_urls. Перед каждой проверкой оригинала группы выполни direct_search.py RUN original URL и открывай только при open=true. Если хватает лимита после нового поиска, подтяни тексты авторов для ранее сохранённых карточек без author_description через hit-import. Пропускай known_hit при создании новых карточек.  '
            'Выполни python3 -B hit_gallery.py RUN для локального кеша фотографий, затем finish HitHouse --terms monthly yearly. '
            f'На Facebook Marketplace используй source для каждого выбранного района. Поисковые слова для типов жилья: {keywords}. '
            'Смотри выдачу по типу жилья и району, затем добавь yearly для проверки длинных сроков. При видимой старой дате не открывай карточку, не листай за границу в хронологической выдаче. '
            'Сначала просмотри выдачу выбранных районов и сроков, чтобы распределить общий лимит открытий. '
            'Для статистики передавай все фактически видимые номера карточек выдачи партиями через stdin в direct_search.py RUN scan РАЙОН с JSON {ids:[...]}. Повторные номера в выдаче того же района за день учитываются один раз. '
            f'Используй reserve перед открытием, save с дословным видимым описанием автора (author_description) и до {PHOTO_LIMIT} разных фотографий из галереи, skip для старых и заведомо неподходящих. '
            'В skip и fail передавай --area РАЙОН выдачи для подсчёта проверенных карточек. '
            'Если у объявления меньше фотографий, сохрани все доступные. Галереи уже добавленных до прогона вилл не пополняй. '
            'Если в HitHouse нет фото, проверь медиа в оригинале в рамках лимита: обычные фотографии из оригинала передай через original_manifest. '
            'Если фотографий нет и в самом объявлении показано видео виллы, запусти его без звука, выбери чёткий кадр жилья и сделай tab.screenshot({clip}) только по видимому изображению видео без панелей, подписей и чёрных полей. '
            'При save или hit-import передай этот кадр в video_frame (base64 PNG/JPEG, до 2,25 МБ) и точную ссылку открытой карточки в video_source. Кадр заменяет фото и для предложений без цены. '
            'Когда проверены оба срока, вызови finish РАЙОН --terms monthly yearly для каждого выбранного района. Название из нескольких слов передавай в кавычках. До 15 открытий Facebook за заход в сумме, '
            'включая проверку ссылок из HitHouse; ленту и фотографии HitHouse читай внутри самого сервиса. '
            'В каждом открытом оригинале с картой Facebook раскрой «Посмотреть местоположение из объявления». '
            'Дождись загрузки карты и метки, сделай снимок только видимой карты этого объекта через tab.screenshot({clip}). '
            'Включи base64 JPEG или PNG в map_image при save или hit-import. Для уже сохранённого оригинала используй '
            f'http://127.0.0.1:8766/map-import.html?run={run} с JSON {{original,map_image}}. '
            'Если карты нет, оставь поле пустым. Не используй карту зоны поиска, карту фильтра Marketplace или фото жилья вместо карты. '
            'Если не удалось проверить один из сроков, вызови error ИСТОЧНИК --reason с фактической причиной, затем продолжи другой источник. Проверяй status между партиями. '
            f'Перед завершением районов выполни python3 -B telegram_groups.py {run} list. Для каждой выданной группы '
            'найди точное @имя в Telegram Web и открой её историю в фоне. Через календарь перейди к дате from и '
            'просмотри сообщения до самого нового включительно. Собери номера реально показанных публичных публикаций за этот период. '
            'Сохраняй фактически прочитанные публикации небольшими партиями через '
            f'http://127.0.0.1:8766/group-import.html?run={run} с JSON {{source,posts:[{{id,date,text}}]}}. '
            'id — публичный номер, date — дата оригинала по Бали, text — полный видимый текст. '
            'После каждой партии выполни group_feeds.py RUN drain URL. Только после проверки всей ленты — group_feeds.py RUN finish URL; ноль допустим лишь для проверенной пустой ленты. '
            'При неполной проверке — group_feeds.py RUN error URL --reason ПРИЧИНА. Не отмечай пустую ленту без просмотра. '
            'Также выполни group_feeds.py RUN list для добавленных групп Facebook и страниц автора внутри группы. '
            'Если есть ограничение в reason, запиши error для выданных групп и не открывай Facebook. '
            'Обработай сохранённые pending из list в рамках общего лимита. Для вложенного объекта Marketplace передавай attached_marketplace после проверки и сохранения этой карточки. '
            'Проверь каждую ленту в фоне по датам и условиям поиска, для страницы автора только его публикации. '
            'По конкретным оригиналам соблюдай общий лимит через direct_search.py RUN original URL. '
            'В ту же форму передавай {source,title,group_alias,posts:[{id,date,url,author_id,listing}]}. '
            'Для подходящего нового поста listing включает поля как для Marketplace, описание автора и manifest. '
            'Для проверенных неподходящих и ранее сохранённых достаточно id,date,url и author_id для страницы автора. '
            'Для ещё не разобранных передай pending=true и видимый текст в text: панель сохранит очередь на следующий заход. '
            'В группе ищи по каждому выбранному району с переключателем «Сначала новое» и проверяй дату оригинала. '
            'После партий drain URL, после полного просмотра finish URL, при лимите или неполном чтении error URL --reason. '
            'Показывай фактический прогресс. Это только сбор, продавцам не писать. После работы закрой служебные вкладки этого прогона, оставь панель и пользовательские вкладки.')
    prompt+=" Если source вернул open=false, запиши причину через error и пропусти источник. "+BROWSER_GUIDANCE
    status=notify(chat,prompt)
    with app.db("work") as db:
        if setting(db,"run_id")==run and setting(db,"search_dispatch")=="sending" and setting(db,"paused")=="0":
            put(db,"search_dispatch",status)
            put(db,"dispatch_at",now())
            if status in ("failed","unconfirmed"):
                search_progress.end(db,"dispatch_error")


def notify(chat,prompt):
    cli=shutil.which("codex") or str(Path.home()/".local/bin/codex")
    try:
        subprocess.run([cli,"app-server","daemon","start"],stdin=subprocess.DEVNULL,
                       capture_output=True,timeout=20)
        result=subprocess.run([cli,"queue","--thread",chat,"--message",prompt,"--resume"],
                              cwd=Path(__file__).resolve().parent,stdin=subprocess.DEVNULL,
                              capture_output=True,text=True,timeout=20)
        output=(result.stderr+" "+result.stdout).lower()
        if result.returncode:
            status="failed"
        elif "already has an active writer" in output:
            status="queued"
        elif re.search(r'(?:failed|unable|could not|cannot).{0,65}(?:resume|daemon|connect)|resume.{0,40}failed',output):
            status="unconfirmed"
        else:status="queued"
    except (OSError,subprocess.SubprocessError):
        status="failed"
    return status
