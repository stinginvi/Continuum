"""编号迁移。每个版本在一笔事务中执行，禁止在此添加 COMMIT。"""

MIGRATIONS = (
    """
    CREATE TABLE vault(key BLOB NOT NULL);
    CREATE TABLE project(
      id TEXT PRIMARY KEY, name BLOB NOT NULL, name_key BLOB UNIQUE NOT NULL,
      revision INTEGER DEFAULT 0, policy_revision INTEGER DEFAULT 0
    );
    CREATE TABLE branch(
      project TEXT PRIMARY KEY REFERENCES project, id TEXT UNIQUE NOT NULL
    );
    CREATE TABLE label(
      project TEXT REFERENCES project, id TEXT, kind TEXT NOT NULL,
      name BLOB NOT NULL, name_key BLOB NOT NULL,
      PRIMARY KEY(project,id), UNIQUE(project,kind,name_key)
    );
    CREATE TABLE binding(
      project TEXT REFERENCES project, id TEXT, root_key BLOB UNIQUE,
      revision INTEGER DEFAULT 1, enabled INTEGER DEFAULT 0, PRIMARY KEY(project,id)
    );
    CREATE TABLE session(
      project TEXT REFERENCES project, id TEXT, platform TEXT NOT NULL,
      title BLOB NOT NULL, title_key BLOB NOT NULL, binding TEXT,
      PRIMARY KEY(project,id), UNIQUE(project,platform,title_key),
      FOREIGN KEY(project,binding) REFERENCES binding(project,id)
    );
    CREATE TABLE batch(
      project TEXT, session TEXT, id TEXT, digest BLOB NOT NULL, received TEXT NOT NULL,
      PRIMARY KEY(project,id), UNIQUE(project,session,digest),
      FOREIGN KEY(project,session) REFERENCES session(project,id)
    );
    CREATE TABLE message(
      project TEXT, id TEXT, session TEXT NOT NULL, batch TEXT NOT NULL,
      ordinal INTEGER NOT NULL, source_key BLOB, source_ref BLOB, rev INTEGER NOT NULL,
      prior TEXT, role TEXT NOT NULL, occurred TEXT, imported TEXT NOT NULL,
      body BLOB NOT NULL, body_key BLOB NOT NULL, pending INTEGER NOT NULL,
      missing INTEGER NOT NULL, current INTEGER NOT NULL, created_revision INTEGER NOT NULL,
      PRIMARY KEY(project,id), UNIQUE(project,session,ordinal,rev),
      UNIQUE(project,session,source_key,rev),
      FOREIGN KEY(project,prior) REFERENCES message(project,id),
      FOREIGN KEY(project,session) REFERENCES session(project,id),
      FOREIGN KEY(project,batch) REFERENCES batch(project,id)
    );
    CREATE UNIQUE INDEX head ON message(project,session,ordinal) WHERE current=1;
    CREATE TABLE span(
      project TEXT, id TEXT, message TEXT NOT NULL,
      start_cp INTEGER NOT NULL, end_cp INTEGER NOT NULL,
      mode TEXT NOT NULL CHECK(mode IN ('summary','local','isolated')),
      CHECK(start_cp>=0 AND end_cp>start_cp), PRIMARY KEY(project,id),
      FOREIGN KEY(project,message) REFERENCES message(project,id)
    );
    CREATE INDEX spans ON span(project,message);
    CREATE TABLE span_label(
      project TEXT, span TEXT, label TEXT, PRIMARY KEY(project,span,label),
      FOREIGN KEY(project,span) REFERENCES span(project,id) ON DELETE CASCADE,
      FOREIGN KEY(project,label) REFERENCES label(project,id)
    );
    CREATE TABLE permission(
      project TEXT, recipient TEXT, action TEXT, revision INTEGER NOT NULL,
      allow_summary INTEGER NOT NULL, PRIMARY KEY(project,recipient,action),
      FOREIGN KEY(project,recipient) REFERENCES label(project,id)
    );
    CREATE TABLE grant_source(
      project TEXT, recipient TEXT, action TEXT, session TEXT, through_revision INTEGER NOT NULL,
      include_future INTEGER NOT NULL, PRIMARY KEY(project,recipient,action,session),
      FOREIGN KEY(project,recipient,action) REFERENCES permission ON DELETE CASCADE,
      FOREIGN KEY(project,session) REFERENCES session(project,id)
    );
    CREATE TABLE grant_category(
      project TEXT, recipient TEXT, action TEXT, category TEXT,
      PRIMARY KEY(project,recipient,action,category),
      FOREIGN KEY(project,recipient,action) REFERENCES permission ON DELETE CASCADE,
      FOREIGN KEY(project,category) REFERENCES label(project,id)
    );
    CREATE TABLE suppression(
      project TEXT REFERENCES project, kind TEXT, digest BLOB, PRIMARY KEY(project,kind,digest)
    );
    CREATE TABLE job(
      project TEXT, batch TEXT, input_revision INTEGER NOT NULL, state TEXT NOT NULL,
      PRIMARY KEY(project,batch), FOREIGN KEY(project,batch) REFERENCES batch(project,id)
    );
    """,
    """
    CREATE TABLE guard(
      project TEXT,span TEXT,signature BLOB,
      PRIMARY KEY(project,span,signature),
      FOREIGN KEY(project,span) REFERENCES span(project,id) ON DELETE CASCADE
    );
    CREATE TABLE fork(
      project TEXT REFERENCES project, id TEXT, title BLOB NOT NULL,
      name_key BLOB NOT NULL, parent TEXT NOT NULL, anchor TEXT, base_revision INTEGER,
      PRIMARY KEY(project,id), UNIQUE(project,name_key)
    );
    CREATE TABLE memory(
      project TEXT REFERENCES project, id TEXT, branch TEXT NOT NULL, message TEXT,
      start_cp INTEGER NOT NULL, end_cp INTEGER NOT NULL, kind TEXT NOT NULL,
      op TEXT NOT NULL, slot BLOB NOT NULL, variant BLOB NOT NULL,
      condition_key BLOB, payload BLOB, dependency TEXT, target TEXT,
      occurred TEXT, starts TEXT, ends TEXT, removed TEXT, hidden INTEGER DEFAULT 0,
      created_revision INTEGER NOT NULL, PRIMARY KEY(project,id),
      FOREIGN KEY(project,message) REFERENCES message(project,id),
      FOREIGN KEY(project,dependency) REFERENCES memory(project,id),
      FOREIGN KEY(project,target) REFERENCES memory(project,id)
    );
    CREATE INDEX evidence_by_message ON memory(project,message);
    CREATE INDEX memory_by_key ON memory(project,branch,slot);
    CREATE TABLE inheritance(
      project TEXT, branch TEXT, memory TEXT, PRIMARY KEY(project,branch,memory),
      FOREIGN KEY(project,branch) REFERENCES fork(project,id),
      FOREIGN KEY(project,memory) REFERENCES memory(project,id)
    );
    CREATE TABLE route(
      project TEXT, session TEXT, branch TEXT NOT NULL, PRIMARY KEY(project,session),
      FOREIGN KEY(project,session) REFERENCES session(project,id) ON DELETE CASCADE
    );
    CREATE TABLE delivery(
      project TEXT REFERENCES project,id TEXT,branch TEXT,recipient TEXT,
      revision INTEGER, policy_revision INTEGER, digest BLOB, method TEXT, delivered TEXT,
      PRIMARY KEY(project,id)
    );
    CREATE TABLE delivery_item(
      project TEXT,delivery TEXT, memory TEXT,ordinal INTEGER,
      PRIMARY KEY(project,delivery,memory),
      FOREIGN KEY(project,delivery) REFERENCES delivery(project,id) ON DELETE CASCADE,
      FOREIGN KEY(project,memory) REFERENCES memory(project,id)
    );
    CREATE TABLE deletion_block(
      project TEXT REFERENCES project,id TEXT,kind TEXT,created TEXT,
      PRIMARY KEY(project,id)
    );
    CREATE TABLE blocked_key(
      project TEXT, block_id TEXT,kind TEXT,digest BLOB,
      PRIMARY KEY(project,block_id,kind,digest),
      FOREIGN KEY(project,block_id) REFERENCES deletion_block(project,id) ON DELETE CASCADE
    );
    """,
    """
    CREATE TABLE auto_state(
      id INTEGER PRIMARY KEY CHECK(id=1), enabled INTEGER NOT NULL, revision INTEGER NOT NULL,
      generation TEXT NOT NULL, dismissed INTEGER NOT NULL
    );
    INSERT INTO auto_state VALUES (1,0,0,'',0);
    CREATE TABLE agent_link(
      id TEXT PRIMARY KEY, project TEXT REFERENCES project, branch TEXT NOT NULL,
      adapter TEXT NOT NULL, root_key BLOB UNIQUE NOT NULL, recipient TEXT UNIQUE NOT NULL,
      phase TEXT NOT NULL, manifest BLOB NOT NULL, verified INTEGER DEFAULT 0,
      FOREIGN KEY(project,recipient) REFERENCES label(project,id)
    );
    CREATE TABLE consent(
      id TEXT PRIMARY KEY, connection TEXT, operation TEXT, utc INTEGER,
      policy_revision INTEGER, detail BLOB NOT NULL
    );
    CREATE TABLE activity(
      id TEXT PRIMARY KEY, connection TEXT, project TEXT, branch TEXT, session_key TEXT, utc INTEGER,
      revision INTEGER, policy_revision INTEGER, reason TEXT, elapsed INTEGER,
      count INTEGER, chars INTEGER, evidence BLOB
    );
    CREATE INDEX latest_activity ON activity(utc);
    """,
    """
    CREATE TABLE capture_preferences(id INTEGER PRIMARY KEY CHECK(id=1), payload BLOB NOT NULL);
    CREATE TABLE capture_binding(
      id TEXT PRIMARY KEY, root_key BLOB UNIQUE NOT NULL, project TEXT REFERENCES project,
      state TEXT NOT NULL, details BLOB NOT NULL
    );
    CREATE TABLE capture_grant(
      project TEXT, recipient TEXT, action TEXT CHECK(action='auto'), binding TEXT, category TEXT, since REAL,
      PRIMARY KEY(project,recipient,action),
      FOREIGN KEY(project,recipient,action) REFERENCES permission ON DELETE CASCADE,
      FOREIGN KEY(project,binding) REFERENCES binding(project,id)
    );
    CREATE TABLE capture_cursor(
      stream BLOB PRIMARY KEY, binding TEXT NOT NULL, detail BLOB NOT NULL,
      FOREIGN KEY(binding) REFERENCES capture_binding(id)
    );
    CREATE TABLE capture_turn(
      stream BLOB, turn BLOB, identity BLOB NOT NULL, project TEXT, session TEXT,
      batch TEXT, ended REAL, state TEXT NOT NULL, delta BLOB,
      PRIMARY KEY(stream,turn)
    );
    CREATE INDEX capture_batches ON capture_turn(project,batch);
    CREATE TABLE result_link(
      project TEXT, batch TEXT, delivery TEXT, PRIMARY KEY(project,batch),
      FOREIGN KEY(project,batch) REFERENCES batch(project,id) ON DELETE CASCADE,
      FOREIGN KEY(project,delivery) REFERENCES delivery(project,id) ON DELETE CASCADE
    );
    """,
    """
    CREATE TABLE raw_install(
        connection TEXT PRIMARY KEY REFERENCES agent_link(id) ON DELETE CASCADE,
        stamp BLOB NOT NULL
    );
    CREATE TABLE raw_grant(
        connection TEXT PRIMARY KEY REFERENCES agent_link(id) ON DELETE CASCADE,
        project TEXT NOT NULL REFERENCES project(id), revision INTEGER NOT NULL,
        policy_revision INTEGER NOT NULL, scope BLOB NOT NULL
    );
    CREATE TABLE raw_span(
        connection TEXT REFERENCES raw_grant(connection) ON DELETE CASCADE,
        project TEXT, span TEXT, PRIMARY KEY(connection,project,span),
        FOREIGN KEY(project,span) REFERENCES span(project,id) ON DELETE CASCADE
    );
    CREATE TABLE raw_event(
        id INTEGER PRIMARY KEY, activity TEXT NOT NULL REFERENCES activity(id) ON DELETE CASCADE,
        utc INTEGER NOT NULL, number INTEGER, outcome TEXT NOT NULL, chars INTEGER NOT NULL
    );
    CREATE INDEX raw_event_activity ON raw_event(activity);
    CREATE TABLE quote_guard(project TEXT REFERENCES project(id),prefix BLOB,size INTEGER,digest BLOB,PRIMARY KEY(project,prefix,size,digest));
    """,
)
