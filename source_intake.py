"""First additions and search results by discovery source and Bali date."""

def search_day(db):
    return db.execute("""SELECT coalesce(date((SELECT v FROM settings WHERE k='progress_started'),'+8 hours'),
                         date('now','+8 hours'))""").fetchone()[0]


def observe(db, source, items):
    day = search_day(db)
    db.executemany("""INSERT INTO source_screening(day,source,title,item,seen)
        VALUES(?,?,?,?,1) ON CONFLICT(day,source,item) DO UPDATE SET seen=1""",
        ((day,source["url"],source["title"],str(item)) for item in items))


def record_total(db, source, observed):
    db.execute("""INSERT INTO source_screening_totals VALUES(?,?,?,?)
        ON CONFLICT(day,source) DO UPDATE SET observed=max(observed,excluded.observed)""",
        (search_day(db),source["url"],source["title"],observed))


def review(db, source, item, result):
    db.execute("""INSERT INTO source_screening(day,source,title,item,result) VALUES(?,?,?,?,?)
        ON CONFLICT(day,source,item) DO UPDATE SET result=excluded.result""",
        (search_day(db),source["url"],source["title"],str(item),result))


def screening_history(db):
    return [dict(r) for r in db.execute("""WITH items AS (
        SELECT day,source,min(title) AS title,count(*) AS total,max(seen) AS observed,
               count(CASE WHEN result<>'failed' THEN 1 END) AS checked,
               count(CASE WHEN result IN ('match','yearly') THEN 1 END) AS matched
        FROM source_screening GROUP BY day,source
    ), keys AS (
        SELECT day,source FROM items UNION SELECT day,source FROM source_screening_totals
    )
    SELECT k.day,k.source,coalesce(nullif(s.title,''),i.title,t.title) AS title,
        CASE WHEN i.observed=1 OR t.observed IS NOT NULL THEN max(coalesce(i.total,0),coalesce(t.observed,0)) END AS seen,
        coalesce(i.checked,0) AS checked,coalesce(i.matched,0) AS matched
    FROM keys k LEFT JOIN items i USING(day,source)
    LEFT JOIN source_screening_totals t USING(day,source)
    LEFT JOIN sources s ON s.url=k.source ORDER BY k.day,k.source""")]

def initialize(db):
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='source_intake'").fetchone():
        return
    with db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='source_intake'").fetchone():
            return
        # Keep the history even if a source or its villa is later removed.
        db.execute("""CREATE TABLE source_intake (
            villa TEXT PRIMARY KEY, day TEXT, source_url TEXT NOT NULL, source_title TEXT NOT NULL,
            run TEXT NOT NULL DEFAULT ''
        )""")
        # Older imports logged titles, not IDs. If a title spans days, match
        # the complete three-title insertion sequence, or leave the day unknown.
        db.execute("""WITH cards AS (
            SELECT v.*,lag(substr(title,1,150)) OVER (ORDER BY rowid) AS preceding,
                   lead(substr(title,1,150)) OVER (ORDER BY rowid) AS following FROM villas v
        ), events AS (
            SELECT detail,date(stamp,'+8 hours') AS day,lag(detail) OVER (ORDER BY n) AS preceding,
                   lead(detail) OVER (ORDER BY n) AS following FROM activity WHERE agent='Поиск'
                   AND detail IN (SELECT substr(title,1,150) FROM cards)
        ), dates AS (
            SELECT detail,min(day) AS day FROM events GROUP BY detail HAVING min(day)=max(day)
        ), sequences AS (
            SELECT preceding,detail,following,min(day) AS day FROM events GROUP BY preceding,detail,following
            HAVING min(day)=max(day)
        )
        INSERT INTO source_intake(villa,day,source_url,source_title)
        SELECT v.id,coalesce(d.day,q.day),coalesce(
            (SELECT g.source_url FROM group_feed_posts g JOIN sources s ON s.url=g.source_url
             WHERE v.source='Facebook Marketplace' AND g.added=1
               AND json_extract(g.payload,'$.attached_marketplace')=v.url ORDER BY g.rowid LIMIT 1),
            (SELECT s.url FROM source_villas sv JOIN sources s ON s.url=sv.source_url
             WHERE sv.villa=v.id AND (s.title=v.source OR
                 (v.source='Facebook Marketplace' AND s.url LIKE '%facebook.com/marketplace/%'))
             ORDER BY sv.rowid LIMIT 1),
            (SELECT min(s.url) FROM sources s WHERE s.title=v.source HAVING count(*)=1),''),
            coalesce(nullif(v.source,''),'Источник не указан')
        FROM cards v LEFT JOIN dates d ON d.detail=substr(v.title,1,150)
        LEFT JOIN sequences q ON q.detail=substr(v.title,1,150)
            AND q.preceding=v.preceding AND q.following=v.following
        WHERE v.alternative=0 AND coalesce(v.source,'') NOT LIKE 'Предложение агента%'
          AND (EXISTS (SELECT 1 FROM search_cards c WHERE c.villa=v.id) OR
               EXISTS (SELECT 1 FROM source_villas sv WHERE sv.villa=v.id))""")
        db.execute("""UPDATE source_intake SET source_title=(
            SELECT coalesce(nullif(s.title,''),source_intake.source_title) FROM sources s WHERE s.url=source_intake.source_url
        ) WHERE source_url<>''""")


def record(db, villa, stamp, url, title):
    db.execute("""INSERT OR IGNORE INTO source_intake(villa,day,source_url,source_title,run)
                  VALUES(?,date(?,'+8 hours'),?,?,coalesce((SELECT v FROM settings WHERE k='run_id'),''))""",
               (villa, stamp, url, title or url or 'Источник не указан'))


def history(db):
    return [dict(r) for r in db.execute("""SELECT i.day,
        coalesce(nullif(i.source_url,''),i.source_title) AS source,
        coalesce(nullif(s.title,''),min(i.source_title)) AS title,count(*) AS count
        FROM source_intake i LEFT JOIN sources s ON s.url=i.source_url
        GROUP BY i.day,coalesce(nullif(i.source_url,''),i.source_title)
        ORDER BY i.day,source""")]
