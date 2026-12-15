"""Nexent 2.8.5 backend worker, supplied on stdin by nexent_kb.py.

Only the fixed public corpus is accepted. No model credentials or session
tokens leave the container. The original MinIO objects are never replaced.
"""
import asyncio
import base64
from collections import defaultdict
import hashlib
import io
import json
import math
import time

NAME = "EcoAudit v2.1 · 公开规范与跨行业样本 01"
PARK_NAME = "EcoAudit v2.2 · 园区排放与环评复核 01"


def kb_name(args):
    return PARK_NAME if args.get("park") else NAME


class CheckError(Exception):
    """Contains a static stage code only."""


def check(ok, code):
    if not ok:
        raise CheckError(code)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def compact(text):
    return "".join(text.split())


def identity(args):
    from database.client import get_db_session
    from database.db_models import AgentInfo, ModelRecord
    from database.model_management_db import get_model_by_model_id
    from management.services.model.resolver import create_embedding_model

    with get_db_session() as db:
        agent = db.query(AgentInfo).filter_by(agent_id=args["baseline"], version_no=0, delete_flag="N").one()
        check(agent.name == "ecoaudit_coating_review" and agent.ingroup_permission == "PRIVATE"
              and agent.created_by and agent.tenant_id, "wrong_baseline")
        owner, tenant = agent.created_by, agent.tenant_id
        model = db.query(ModelRecord).filter_by(tenant_id=tenant, model_id=args["model"],
                                                delete_flag="N", connect_status="available").one()
        check(model.model_type in ("embedding", "multi_embedding"), "wrong_model_type")
        if args.get("park"):
            check(model.model_name == "qwen3-vl-embedding", "wrong_park_embedding")
    return owner, tenant, create_embedding_model(get_model_by_model_id(args["model"], tenant))


def bind(args, owner, tenant, embedding, vdb):
    from database.client import get_db_session
    from database.knowledge_db import KnowledgeRecord
    from management.services.knowledge_base.management import KnowledgeBaseManagementService
    from management.services.knowledge_base.permission import (require_knowledge_base_edit_permission,
                                                               require_knowledge_base_read_permission)

    name = kb_name(args)

    def lookup():
        with get_db_session() as db:
            record = db.query(KnowledgeRecord).filter_by(tenant_id=tenant, knowledge_name=name,
                                                        delete_flag="N").one_or_none()
            if record is None:
                return None
            check(record.created_by == owner and record.ingroup_permission == "PRIVATE"
                  and not record.group_ids and record.preserve_source_file
                  and record.embedding_model_id == args["model"], "owner_or_embedding_mismatch")
            return record.index_name, record.knowledge_id

    binding = lookup()
    if binding is None:
        check(args["publish"], "publish_required")
        vector, = embedding.get_embeddings(["工业涂装 公开规范"], timeout=15, retries=1)
        validate_vector(vector, embedding.embedding_dim)
        created = KnowledgeBaseManagementService.create_knowledge_base(
            knowledge_name=name, embedding_dim=len(vector), embedding_model_id=args["model"], vdb_core=vdb,
            user_id=owner, tenant_id=tenant, user_role="USER", ingroup_permission="PRIVATE", preserve_source_file=True)
        binding = lookup()
        check(binding and binding[0] == created["id"], "private_index_not_created")
    index, knowledge_id = binding
    check(vdb.check_index_exists(index), "index_missing")
    require_knowledge_base_read_permission(index, owner, tenant)
    if args["publish"]:
        require_knowledge_base_edit_permission(index, owner, tenant)
    return index, knowledge_id


def check_records(rows, documents, read_source):
    existing = {}
    for row in rows:
        filename = row["original_filename"]
        check(filename in documents and filename not in existing, "unexpected_or_duplicate_document")
        check(row["status"] not in ("FAILED", "DELETED", "DELETE_REQUESTED", "UPLOADING"), "lifecycle_unready")
        check(sha(read_source(row)) == documents[filename]["sha256"], "stored_source_changed")
        existing[filename] = row
    return existing


async def submit(index, owner, tenant, missing):
    from fastapi import UploadFile
    from consts.model import ProcessParams
    from consts.task_recovery import CONFIG_SERVICE_NAME
    from management.services.file.service import upload_files_impl
    from management.services.knowledge_base.ingestion import trigger_data_process
    from management.services.permission.identity.authentication_helpers import generate_session_jwt

    files = []
    for filename, doc in missing.items():
        raw = base64.b64decode(doc["body"], validate=True)
        check(sha(raw) == doc["sha256"], "bad_input_sha")
        files.append(UploadFile(file=io.BytesIO(raw), filename=filename, size=len(raw)))
    upload = await upload_files_impl("minio", files, None, index, owner, uploader_tenant_id=tenant,
                                     upload_owner_service=CONFIG_SERVICE_NAME)
    errors, paths, names = upload
    check(not errors and len(paths) == len(names) == len(missing) and set(names) == set(missing), "upload_failed")
    records = {r["original_filename"]: r for r in upload.file_records}
    inputs = [dict(path_or_url=path, filename=name, file_id=records[name]["file_id"])
              for path, name in zip(paths, names)]
    # Same request contract as Nexent's native file upload and DataProcess apps.
    params = ProcessParams(chunking_strategy="basic", source_type="minio", index_name=index,
                           authorization=generate_session_jwt(owner))
    task = await trigger_data_process(inputs, params)
    check(task and not (isinstance(task, dict) and task.get("status") == "error"), "dataprocess_not_accepted")


def wait_for_files(query, names, timeout):
    deadline = time.monotonic() + timeout
    while True:
        rows = query()
        check(len(rows) == len(names) and {r["original_filename"] for r in rows} == names, "document_set_changed")
        check(all(r["status"] != "FAILED" for r in rows), "dataprocess_failed")
        if all(r["status"] == "COMPLETED" for r in rows):
            return
        check(time.monotonic() < deadline, "dataprocess_timeout")
        time.sleep(2)


def validate_vector(vector, dimension):
    check(len(vector) == dimension and dimension > 0 and any(vector)
          and all(math.isfinite(x) for x in vector), "invalid_vector")


def verify_chunks(vdb, index, embedding, records, documents, *, publish=False):
    # The official SDK omits vectors from get_index_chunks. Use its authenticated
    # client for an additional read-only check of each actual stored vector.
    result = vdb.client.search(index=index, size=500, query={"match_all": {}}, track_total_hits=True)["hits"]
    check(result["total"]["value"] == len(result["hits"]), "too_many_chunks")
    contents, ids, fixes = defaultdict(list), {}, {}
    for hit in result["hits"]:
        row = hit["_source"]
        name = row["filename"]
        check(hit["_index"] == index and name in records and row["source_type"] == "minio"
              and row["path_or_url"] == records[name]["object_name"], "wrong_chunk_source")
        validate_vector(row["embedding"], embedding.embedding_dim)
        contents[name].append(compact(row["content"]))
        ids[name] = hit["_id"]
    for name, doc in documents.items():
        # These short public notes should each be a single intact chunk.
        raw = base64.b64decode(doc["body"], validate=True).decode("utf-8")
        original = compact(raw)
        check(original and len(contents[name]) == 1, "missing_split_or_duplicate_chunk")
        if contents[name] != [original]:
            # v2.8.5 basic TXT processing can strip every ASCII hyphen in
            # a standard identifier and URL. Never tolerate arbitrary drift.
            check(publish and contents[name] == [original.replace("-", "")], "chunk_text_changed")
            fixes[name] = raw
    for name, raw in fixes.items():
        vector, = embedding.get_embeddings([raw])
        validate_vector(vector, embedding.embedding_dim)
        vdb.update_chunk(index, ids[name], {"content": raw, "embedding": vector})
    if fixes:
        verified, _ = verify_chunks(vdb, index, embedding, records, documents)
        return verified, sorted(fixes)
    return contents, []


def query_result(tool, item, name, contents):
    start = time.monotonic()
    output = json.loads(tool.forward(query=item["question"]))
    elapsed = round((time.monotonic() - start) * 1000)
    # Only allow a title from this verified index and text from that exact original.
    matches = []
    for row in output["results"]:
        title, text = row["title"], compact(row["text"])
        check(title in contents and text in contents[title], "retrieval_source_mismatch")
        matches.append(title)
    rank = matches.index(name) + 1 if name in matches else None
    return dict(expected=name, question=item["question"], returned=matches, rank=rank, elapsed_ms=elapsed)


def retrieve(vdb, embedding, index, documents, contents, mode, name=NAME):
    from nexent.core.tools.knowledge_base_search_tool import KnowledgeBaseSearchTool

    tool = KnowledgeBaseSearchTool(index_names=[index], allowed_index_names=[index],
                                   search_mode=mode, top_k=3, observer=None, embedding_model=embedding,
                                   rerank=False, rerank_model_name="", rerank_model=None, vdb_core=vdb,
                                   display_name_to_index_map={name:index}, document_paths=None)
    tests = [query_result(tool, doc, name, contents) for name, doc in documents.items()]
    return dict(queries=len(tests), top1=sum(t["rank"] == 1 for t in tests),
                top3=sum(t["rank"] is not None for t in tests), checks=tests)


def run(args):
    from database.attachment_db import get_file_stream
    from database.knowledge_file_lifecycle_db import list_file_records
    from management.services.knowledge_base.common import get_vector_db_core
    from management.services.knowledge_base.mount import MANAGED_CLASSES

    check("KnowledgeBaseSearchTool" in MANAGED_CLASSES, "native_search_not_installed")
    owner, tenant, embedding = identity(args)
    vdb = get_vector_db_core(tenant_id=tenant)
    index, knowledge_id = bind(args, owner, tenant, embedding, vdb)
    documents = args["documents"]

    def query():
        return list_file_records(index_name=index, tenant_id=tenant)

    def source(row):
        check(row["created_by"] == owner and row["index_name"] == index, "source_owner_mismatch")
        with get_file_stream(object_name=row["object_name"]) as stream:
            return stream.read()

    existing = check_records(query(), documents, source)
    missing = {k: v for k,v in documents.items() if k not in existing}
    if missing:
        check(args["publish"], "missing_documents")
        asyncio.run(submit(index, owner, tenant, missing))
    wait_for_files(query, set(documents), args["timeout"])
    records = check_records(query(), documents, source)
    contents, restored = verify_chunks(vdb, index, embedding, records, documents, publish=args["publish"])
    searches = {mode:retrieve(vdb, embedding, index, documents, contents, mode, kb_name(args)) for mode in args["modes"]}
    sources = {name:dict(status=r["status"], sha256=documents[name]["sha256"], chunks=len(contents[name]))
               for name, r in records.items()}
    # Display the scoped binding only in the operator's terminal, not in the committed report.
    return dict(index=index, knowledge_id=knowledge_id, report=dict(
        corpus=kb_name(args),
        nexent="2.8.5", permission="PRIVATE", tool="KnowledgeBaseSearchTool.forward", top_k=3,
        dimension=embedding.embedding_dim, index_sha256=sha(index.encode()), submitted=len(missing),
        restored_hyphens=restored, sources=sources, searches=searches,
        passed=all(r["top3"] == len(documents) for r in searches.values())))


if __name__ == "__main__":
    try:
        print("KB_RESULT " + json.dumps(run(payload), ensure_ascii=True, allow_nan=False))
    except CheckError as exc:
        print("KB_ERROR " + str(exc))
        raise SystemExit(1)
    except Exception as exc:
        # Exception messages and backend logs may contain request bodies, credentials or object paths.
        print("KB_ERROR " + type(exc).__name__)
        raise SystemExit(1)
