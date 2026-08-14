"""MongoDB MCP 工具（pymongo）。

对本地 / 远程 MongoDB 实例执行 CRUD、查询、聚合、索引等操作。
连接串默认 mongodb://localhost:27017，可用环境变量 MONGODB_URI 覆盖（含认证信息）。

依赖 Agent 侧 mongodb_mcp_session() 保持 stdio session 常驻，
否则模块级 _client 缓存会随 MCP 进程重启而失效。
"""

from __future__ import annotations

import os
import re
from typing import Annotated, Any, Optional

from bson import ObjectId
from bson.json_util import dumps as bson_dumps
from bson.json_util import loads as bson_loads
from mcp.server.fastmcp import FastMCP
from pydantic import Field
from pymongo import MongoClient

mcp = FastMCP("mongodb_tools")

MONGODB_URI = os.getenv("MONGODB_URI", "mongodb://localhost:27017")
_SERVER_SELECTION_TIMEOUT_MS = 5000
_MAX_FIND_LIMIT = 100
_MAX_RESULT_CHARS = 12000

_client: Optional[MongoClient] = None

_HEX_ID_RE = re.compile(r"^[0-9a-fA-F]{24}$")


def _get_client() -> MongoClient:
    """懒加载并缓存全局 MongoClient。"""
    global _client
    if _client is None:
        _client = MongoClient(
            MONGODB_URI,
            serverSelectionTimeoutMS=_SERVER_SELECTION_TIMEOUT_MS,
        )
    return _client


def _parse_json(text: str, default: Any) -> Any:
    """解析 LLM 传入的 JSON 文本；空串/非法时回退到 default。"""
    if text is None or not str(text).strip():
        return default
    try:
        return bson_loads(str(text))  # 兼容普通 JSON 与 $oid/$date 扩展 JSON
    except (ValueError, TypeError):
        return default


def _to_object_id(value: Any) -> Any:
    """把 24 位 hex 字符串转成 ObjectId（仅当恰好是合法 ObjectId）。"""
    if isinstance(value, str) and _HEX_ID_RE.match(value) and ObjectId.is_valid(value):
        return ObjectId(value)
    return value


def _convert_ids(doc: Any) -> Any:
    """递归把 _id 字段的 hex 字符串转成 ObjectId，保证插入/查询语义一致。"""
    if isinstance(doc, dict):
        return {
            key: (_to_object_id(val) if key == "_id" else _convert_ids(val))
            for key, val in doc.items()
        }
    if isinstance(doc, list):
        return [_convert_ids(item) for item in doc]
    return doc


def _format_result(data: Any, ok_note: str = "") -> str:
    """把 BSON 结果序列化成可读 JSON 文本，并限制长度。"""
    text = bson_dumps(data, ensure_ascii=False, indent=2)
    if len(text) > _MAX_RESULT_CHARS:
        text = text[:_MAX_RESULT_CHARS] + "\n... (结果已截断)"
    return (ok_note + "\n" if ok_note else "") + text


def _err(e: Exception) -> str:
    return f"MongoDB 操作失败: {type(e).__name__}: {e}"


# ---------------------------------------------------------------- 基础/元信息


@mcp.tool(
    name="mongo_ping",
    description=(
        "测试 MongoDB 连接并返回服务器信息（版本 / 当前 URI）。"
        "连接串由环境变量 MONGODB_URI 决定（默认 mongodb://localhost:27017）。"
    ),
)
def mongo_ping() -> str:
    try:
        info = _get_client().server_info()
        return (
            f"MongoDB 连接正常。\n"
            f"URI: {MONGODB_URI}\n"
            f"版本: {info.get('version')}\n"
            f"最大BSON: {info.get('maxBsonObjectSize')}"
        )
    except Exception as e:
        return _err(e)


@mcp.tool(
    name="mongo_list_databases",
    description="列出当前 MongoDB 实例上所有数据库名。",
)
def mongo_list_databases() -> str:
    try:
        names = sorted(_get_client().list_database_names())
        return "数据库列表:\n" + ("\n".join(names) if names else "(无)")
    except Exception as e:
        return _err(e)


@mcp.tool(
    name="mongo_list_collections",
    description="列出指定数据库下的所有集合名。",
)
def mongo_list_collections(
    database: Annotated[
        str,
        Field(description="数据库名", examples=["admin", "code_assistant"]),
    ],
) -> str:
    try:
        names = sorted(_get_client()[database].list_collection_names())
        return f"数据库 {database} 的集合列表:\n" + (
            "\n".join(names) if names else "(空)"
        )
    except Exception as e:
        return _err(e)


# ---------------------------------------------------------------- 查询


@mcp.tool(
    name="mongo_find",
    description=(
        "按条件查询集合中的文档，返回最多 limit 条（默认 10，最大 100）。"
        "filter / projection / sort 为 JSON 字符串；"
        "_id 可传 24 位 hex 字符串，会自动转 ObjectId。"
    ),
)
def mongo_find(
    database: Annotated[
        str, Field(description="数据库名", examples=["code_assistant"])
    ],
    collection: Annotated[str, Field(description="集合名", examples=["messages"])],
    filter: Annotated[
        str,
        Field(
            description='查询条件 JSON，如 {"status": "active"}；空字符串表示全部',
            examples=['{"status": "active"}'],
        ),
    ] = "",
    projection: Annotated[
        str,
        Field(
            description='投影 JSON，如 {"_id": 0, "title": 1}；空字符串表示全部字段',
            examples=['{"title": 1, "_id": 0}'],
        ),
    ] = "",
    sort: Annotated[
        str,
        Field(
            description='排序 JSON，如 {"created_at": -1}；空字符串表示不排序',
            examples=['{"created_at": -1}'],
        ),
    ] = "",
    limit: Annotated[
        int,
        Field(description="返回条数（1-100）", examples=[10]),
    ] = 10,
    skip: Annotated[
        int,
        Field(description="跳过的条数", examples=[0]),
    ] = 0,
) -> str:
    try:
        flt = _convert_ids(_parse_json(filter, {}))
        proj = _parse_json(projection, None)
        sort_doc = _parse_json(sort, None)
        if limit <= 0:
            limit = 10
        limit = min(limit, _MAX_FIND_LIMIT)

        cursor = _get_client()[database][collection].find(flt, proj)
        if sort_doc:
            cursor = cursor.sort(list(sort_doc.items()))
        if skip > 0:
            cursor = cursor.skip(skip)
        docs = list(cursor.limit(limit))

        note = f"集合 {database}.{collection} 匹配 {len(docs)} 条（limit={limit}）"
        return _format_result(docs, note)
    except Exception as e:
        return _err(e)


@mcp.tool(
    name="mongo_find_one",
    description=(
        "查询集合中的单条文档（返回第一条匹配）。"
        "filter / projection / sort 为 JSON 字符串；支持按 _id 的 hex 字符串查询。"
    ),
)
def mongo_find_one(
    database: Annotated[
        str, Field(description="数据库名", examples=["code_assistant"])
    ],
    collection: Annotated[str, Field(description="集合名", examples=["users"])],
    filter: Annotated[
        str,
        Field(
            description='查询条件 JSON，如 {"_id": "507f1f77bcf86cd799439011"}',
            examples=['{"_id": "507f1f77bcf86cd799439011"}'],
        ),
    ] = "{}",
    projection: Annotated[
        str,
        Field(
            description="投影 JSON；空字符串表示全部字段",
            examples=['{"name": 1, "_id": 0}'],
        ),
    ] = "",
    sort: Annotated[
        str,
        Field(
            description='排序 JSON，如 {"created_at": -1}；空字符串表示不排序',
            examples=['{"created_at": -1}'],
        ),
    ] = "",
) -> str:
    try:
        flt = _convert_ids(_parse_json(filter, {}))
        proj = _parse_json(projection, None)
        sort_doc = _parse_json(sort, None)
        cursor = _get_client()[database][collection].find(flt, proj)
        if sort_doc:
            cursor = cursor.sort(list(sort_doc.items()))
        try:
            first = next(cursor.limit(1))
            return _format_result(first, f"集合 {database}.{collection} 找到 1 条")
        except StopIteration:
            return f"集合 {database}.{collection} 无匹配文档"
    except Exception as e:
        return _err(e)


@mcp.tool(
    name="mongo_count_documents",
    description="统计集合中匹配条件的文档数量。",
)
def mongo_count_documents(
    database: Annotated[
        str, Field(description="数据库名", examples=["code_assistant"])
    ],
    collection: Annotated[str, Field(description="集合名", examples=["logs"])],
    filter: Annotated[
        str,
        Field(
            description='查询条件 JSON，如 {"level": "error"}；空字符串表示全部',
            examples=['{"level": "error"}'],
        ),
    ] = "",
) -> str:
    try:
        flt = _convert_ids(_parse_json(filter, {}))
        n = _get_client()[database][collection].count_documents(flt)
        return f"集合 {database}.{collection} 匹配 {n} 条"
    except Exception as e:
        return _err(e)


@mcp.tool(
    name="mongo_distinct",
    description="返回集合中指定字段的去重取值列表。",
)
def mongo_distinct(
    database: Annotated[
        str, Field(description="数据库名", examples=["code_assistant"])
    ],
    collection: Annotated[str, Field(description="集合名", examples=["users"])],
    key: Annotated[str, Field(description="字段名", examples=["role"])],
    filter: Annotated[
        str,
        Field(
            description='过滤 JSON，如 {"active": true}；空字符串表示全部',
            examples=['{"active": true}'],
        ),
    ] = "",
) -> str:
    try:
        flt = _convert_ids(_parse_json(filter, {}))
        values = list(_get_client()[database][collection].distinct(key, flt))
        return _format_result(values, f"字段 {key} 的去重值（{len(values)} 个）")
    except Exception as e:
        return _err(e)


@mcp.tool(
    name="mongo_aggregate",
    description=(
        "对集合执行 MongoDB 聚合管道（pipeline 为 JSON 数组字符串）。"
        "注意：不要与 Python list 混淆，传 JSON 字符串即可。"
    ),
)
def mongo_aggregate(
    database: Annotated[
        str, Field(description="数据库名", examples=["code_assistant"])
    ],
    collection: Annotated[str, Field(description="集合名", examples=["orders"])],
    pipeline: Annotated[
        str,
        Field(
            description='聚合管道 JSON 数组，如 [{"$match": {"status": "paid"}}, {"$count": "n"}]',
            examples=['[{"$match": {"status": "paid"}}, {"$count": "n"}]'],
        ),
    ],
) -> str:
    try:
        pipe = _parse_json(pipeline, [])
        if not isinstance(pipe, list):
            return 'pipeline 必须是 JSON 数组，如 [{"$match": {...}}]'
        docs = list(_get_client()[database][collection].aggregate(pipe))
        return _format_result(docs, f"聚合完成，产出 {len(docs)} 条")
    except Exception as e:
        return _err(e)


# ---------------------------------------------------------------- 写入


@mcp.tool(
    name="mongo_insert_one",
    description="向集合插入单条文档，返回插入的 _id。",
)
def mongo_insert_one(
    database: Annotated[
        str, Field(description="数据库名", examples=["code_assistant"])
    ],
    collection: Annotated[str, Field(description="集合名", examples=["users"])],
    document: Annotated[
        str,
        Field(
            description='要插入的文档 JSON，如 {"name": "alice", "role": "admin"}',
            examples=['{"name": "alice", "role": "admin"}'],
        ),
    ],
) -> str:
    try:
        doc = _convert_ids(_parse_json(document, None))
        if not isinstance(doc, dict):
            return "document 必须是 JSON 对象"
        result = _get_client()[database][collection].insert_one(doc)
        return f"已插入 1 条到 {database}.{collection}，_id={result.inserted_id}"
    except Exception as e:
        return _err(e)


@mcp.tool(
    name="mongo_insert_many",
    description="向集合批量插入多条文档，返回插入数量与 _id 列表。",
)
def mongo_insert_many(
    database: Annotated[
        str, Field(description="数据库名", examples=["code_assistant"])
    ],
    collection: Annotated[str, Field(description="集合名", examples=["users"])],
    documents: Annotated[
        str,
        Field(
            description='文档数组 JSON，如 [{"name": "a"}, {"name": "b"}]',
            examples=['[{"name": "a"}, {"name": "b"}]'],
        ),
    ],
) -> str:
    try:
        docs = _convert_ids(_parse_json(documents, None))
        if not isinstance(docs, list):
            return "documents 必须是 JSON 数组"
        result = _get_client()[database][collection].insert_many(docs)
        return (
            f"已插入 {len(result.inserted_ids)} 条到 {database}.{collection}，"
            f"_ids={list(result.inserted_ids)}"
        )
    except Exception as e:
        return _err(e)


@mcp.tool(
    name="mongo_update_one",
    description=(
        "更新集合中第一条匹配 filter 的文档。update 支持 $set/$inc 等操作符。"
        "返回 matched / modified 数量。"
    ),
)
def mongo_update_one(
    database: Annotated[
        str, Field(description="数据库名", examples=["code_assistant"])
    ],
    collection: Annotated[str, Field(description="集合名", examples=["users"])],
    filter: Annotated[
        str,
        Field(
            description='匹配条件 JSON，如 {"_id": "507f1f77bcf86cd799439011"}',
            examples=['{"_id": "507f1f77bcf86cd799439011"}'],
        ),
    ],
    update: Annotated[
        str,
        Field(
            description='更新 JSON，如 {"$set": {"role": "admin"}}',
            examples=['{"$set": {"role": "admin"}}'],
        ),
    ],
    upsert: Annotated[
        bool,
        Field(description="不存在时是否插入", examples=[False]),
    ] = False,
) -> str:
    try:
        flt = _convert_ids(_parse_json(filter, {}))
        upd = _parse_json(update, None)
        if not isinstance(upd, dict):
            return "update 必须是 JSON 对象"
        result = _get_client()[database][collection].update_one(flt, upd, upsert=upsert)
        note = f"matched={result.matched_count}, modified={result.modified_count}"
        if result.upserted_id is not None:
            note += f", upserted_id={result.upserted_id}"
        return f"更新 {database}.{collection}: {note}"
    except Exception as e:
        return _err(e)


@mcp.tool(
    name="mongo_update_many",
    description=(
        "更新集合中所有匹配 filter 的文档。update 支持 $set/$inc 等操作符。"
        "返回 matched / modified 数量。"
    ),
)
def mongo_update_many(
    database: Annotated[
        str, Field(description="数据库名", examples=["code_assistant"])
    ],
    collection: Annotated[str, Field(description="集合名", examples=["users"])],
    filter: Annotated[
        str,
        Field(
            description='匹配条件 JSON，如 {"role": "guest"}',
            examples=['{"role": "guest"}'],
        ),
    ],
    update: Annotated[
        str,
        Field(
            description='更新 JSON，如 {"$set": {"role": "member"}}',
            examples=['{"$set": {"role": "member"}}'],
        ),
    ],
    upsert: Annotated[
        bool,
        Field(description="不存在时是否插入", examples=[False]),
    ] = False,
) -> str:
    try:
        flt = _convert_ids(_parse_json(filter, {}))
        upd = _parse_json(update, None)
        if not isinstance(upd, dict):
            return "update 必须是 JSON 对象"
        result = _get_client()[database][collection].update_many(
            flt, upd, upsert=upsert
        )
        note = f"matched={result.matched_count}, modified={result.modified_count}"
        if result.upserted_id is not None:
            note += f", upserted_id={result.upserted_id}"
        return f"批量更新 {database}.{collection}: {note}"
    except Exception as e:
        return _err(e)


@mcp.tool(
    name="mongo_delete_one",
    description="删除集合中第一条匹配 filter 的文档，返回删除数量。",
)
def mongo_delete_one(
    database: Annotated[
        str, Field(description="数据库名", examples=["code_assistant"])
    ],
    collection: Annotated[str, Field(description="集合名", examples=["users"])],
    filter: Annotated[
        str,
        Field(
            description='匹配条件 JSON，如 {"_id": "507f1f77bcf86cd799439011"}',
            examples=['{"_id": "507f1f77bcf86cd799439011"}'],
        ),
    ],
) -> str:
    try:
        flt = _convert_ids(_parse_json(filter, {}))
        result = _get_client()[database][collection].delete_one(flt)
        return f"已删除 {database}.{collection} 中 {result.deleted_count} 条"
    except Exception as e:
        return _err(e)


@mcp.tool(
    name="mongo_delete_many",
    description="删除集合中所有匹配 filter 的文档，返回删除数量。",
)
def mongo_delete_many(
    database: Annotated[
        str, Field(description="数据库名", examples=["code_assistant"])
    ],
    collection: Annotated[str, Field(description="集合名", examples=["users"])],
    filter: Annotated[
        str,
        Field(
            description="匹配条件 JSON；空字符串表示删除全部（危险操作）",
            examples=['{"role": "guest"}'],
        ),
    ] = "",
) -> str:
    try:
        flt = _convert_ids(_parse_json(filter, {}))
        result = _get_client()[database][collection].delete_many(flt)
        return f"已删除 {database}.{collection} 中 {result.deleted_count} 条"
    except Exception as e:
        return _err(e)


@mcp.tool(
    name="mongo_replace_one",
    description="用新文档整体替换集合中第一条匹配 filter 的文档。",
)
def mongo_replace_one(
    database: Annotated[
        str, Field(description="数据库名", examples=["code_assistant"])
    ],
    collection: Annotated[str, Field(description="集合名", examples=["users"])],
    filter: Annotated[
        str,
        Field(
            description='匹配条件 JSON，如 {"_id": "507f1f77bcf86cd799439011"}',
            examples=['{"_id": "507f1f77bcf86cd799439011"}'],
        ),
    ],
    replacement: Annotated[
        str,
        Field(
            description='替换后的完整文档 JSON，如 {"name": "bob", "role": "admin"}',
            examples=['{"name": "bob", "role": "admin"}'],
        ),
    ],
    upsert: Annotated[
        bool,
        Field(description="不存在时是否插入", examples=[False]),
    ] = False,
) -> str:
    try:
        flt = _convert_ids(_parse_json(filter, {}))
        repl = _convert_ids(_parse_json(replacement, None))
        if not isinstance(repl, dict):
            return "replacement 必须是 JSON 对象"
        result = _get_client()[database][collection].replace_one(
            flt, repl, upsert=upsert
        )
        note = f"matched={result.matched_count}, modified={result.modified_count}"
        if result.upserted_id is not None:
            note += f", upserted_id={result.upserted_id}"
        return f"替换 {database}.{collection}: {note}"
    except Exception as e:
        return _err(e)


# ---------------------------------------------------------------- 索引


@mcp.tool(
    name="mongo_create_index",
    description=(
        '在集合上创建索引。keys 为 JSON 对象或数组，如 {"field": 1} 表示升序、'
        '-1 降序、"text" 文本索引。可选 name / unique。'
    ),
)
def mongo_create_index(
    database: Annotated[
        str, Field(description="数据库名", examples=["code_assistant"])
    ],
    collection: Annotated[str, Field(description="集合名", examples=["users"])],
    keys: Annotated[
        str,
        Field(
            description='索引键 JSON，如 {"email": 1} 或 [["a", 1], ["b", -1]]',
            examples=['{"email": 1}'],
        ),
    ],
    name: Annotated[
        str,
        Field(description="索引名；留空自动生成", examples=["idx_email"]),
    ] = "",
    unique: Annotated[
        bool,
        Field(description="是否唯一索引", examples=[False]),
    ] = False,
) -> str:
    try:
        parsed = _parse_json(keys, None)
        if isinstance(parsed, dict):
            key_spec = list(parsed.items())
        elif isinstance(parsed, list):
            key_spec = [tuple(item) for item in parsed]
        else:
            return "keys 必须是 JSON 对象或数组"
        kwargs = {"unique": unique}
        if name and name.strip():
            kwargs["name"] = name.strip()
        idx = _get_client()[database][collection].create_index(key_spec, **kwargs)
        return f"已在 {database}.{collection} 创建索引: {idx}"
    except Exception as e:
        return _err(e)


@mcp.tool(
    name="mongo_list_indexes",
    description="列出集合上的所有索引（含名称、键、唯一性）。",
)
def mongo_list_indexes(
    database: Annotated[
        str, Field(description="数据库名", examples=["code_assistant"])
    ],
    collection: Annotated[str, Field(description="集合名", examples=["users"])],
) -> str:
    try:
        indexes = list(_get_client()[database][collection].list_indexes())
        return _format_result(indexes, f"集合 {database}.{collection} 的索引")
    except Exception as e:
        return _err(e)


@mcp.tool(
    name="mongo_drop_index",
    description="删除集合上的指定索引（传入索引名）。",
)
def mongo_drop_index(
    database: Annotated[
        str, Field(description="数据库名", examples=["code_assistant"])
    ],
    collection: Annotated[str, Field(description="集合名", examples=["users"])],
    index_name: Annotated[
        str,
        Field(description="索引名", examples=["idx_email"]),
    ],
) -> str:
    try:
        _get_client()[database][collection].drop_index(index_name)
        return f"已删除 {database}.{collection} 上的索引 {index_name}"
    except Exception as e:
        return _err(e)


# ---------------------------------------------------------------- 结构性操作（危险）


@mcp.tool(
    name="mongo_drop_collection",
    description="删除整个集合及其所有数据（危险操作，请谨慎确认）。",
)
def mongo_drop_collection(
    database: Annotated[
        str, Field(description="数据库名", examples=["code_assistant"])
    ],
    collection: Annotated[str, Field(description="集合名", examples=["old_logs"])],
    confirm: Annotated[
        bool,
        Field(description="必须显式传 true 才执行删除", examples=[True]),
    ] = False,
) -> str:
    try:
        if not confirm:
            return "已取消：drop 集合是危险操作，请显式传 confirm=true"
        _get_client()[database][collection].drop()
        return f"已删除集合 {database}.{collection}"
    except Exception as e:
        return _err(e)


@mcp.tool(
    name="mongo_drop_database",
    description="删除整个数据库及其所有集合/数据（危险操作，请谨慎确认）。",
)
def mongo_drop_database(
    database: Annotated[
        str, Field(description="要删除的数据库名", examples=["code_assistant"])
    ],
    confirm: Annotated[
        bool,
        Field(description="必须显式传 true 才执行删除", examples=[True]),
    ] = False,
) -> str:
    try:
        if not confirm:
            return "已取消：drop 数据库是危险操作，请显式传 confirm=true"
        _get_client().drop_database(database)
        return f"已删除数据库 {database}"
    except Exception as e:
        return _err(e)


if __name__ == "__main__":
    mcp.run(transport="stdio")
