"""Typed, narrow memory operations used by the REST bridge and MCP server."""
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from .database import transaction
from .memory_graph import active_fact, audit, compose, search, sync
from .store import ApiError, ensure

class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

class Search(Strict):
    query: str = Field(default="",max_length=512)
    limit: int = Field(default=5,ge=1,le=10)

class Context(Search):
    max_bytes: int = Field(default=2400,ge=256,le=8000)

class Add(Strict):
    artist: str = Field(min_length=1,max_length=80)

class Correct(Strict):
    memory_id: str = Field(min_length=1,max_length=64)
    replacement: str = Field(min_length=1,max_length=80)

class Identify(Strict):
    memory_id: str = Field(min_length=1,max_length=64)

class Call(Strict):
    tool: Literal["search_memory","add_explicit_preference","correct_memory","delete_memory","explain_memory_use","compose_context"]
    arguments: dict

MODELS = {"search_memory":Search,"compose_context":Context,"add_explicit_preference":Add,
          "correct_memory":Correct,"delete_memory":Identify,"explain_memory_use":Identify}

def execute(db, workspace, body, featured):
    from .routes import read, save, memory_action
    try:
        call=Call.model_validate(body)
        args=MODELS[call.tool].model_validate(call.arguments)
    except ValidationError:
        raise ApiError("invalid_tool_arguments",422) from None
    tool=call.tool
    with transaction(db):
        state=read(db,workspace,featured)
        # Reconcile with the authoritative document before every read or mutation.
        # A stale or broken projection can never be returned by these tools.
        sync(db,workspace,state)
        if tool in ("search_memory","compose_context","explain_memory_use"):
            if state["paused"]:
                result={"status":"no_memory","reason":"paused","memory_data":[]}
            elif tool=="search_memory":
                rows=search(db,workspace,args.query,args.limit)
                result={"status":"ok" if rows else "no_memory","memory_data":rows}
            elif tool=="compose_context":
                result=compose(db,workspace,args.query,args.max_bytes,args.limit)
            else:
                row=active_fact(db,workspace,args.memory_id)
                ensure(row,"memory_not_found",404)
                result={"status":"ok","memory_id":row["id"],"source":row["source"],
                        "source_event":row["source_event"],"recorded_at":row["recorded_at"],
                        "valid_from":row["valid_from"],"confidence":row["confidence"],
                        "relation":row["relation"],"policy_class":row["policy_class"],
                        "note":"Explicit user choice; not a claim that an LLM used this memory."}
        else:
            ensure(not state["paused"],"memory_paused",409)
            if tool=="add_explicit_preference":
                artist=args.artist.strip()
                ensure(artist,"invalid_artist")
                artists=state["artists"] if artist in state["artists"] else state["artists"]+[artist]
                state=memory_action(state,{"action":"artists","artists":artists})
            else:
                row=active_fact(db,workspace,args.memory_id)
                ensure(row,"memory_not_found",404)
                if row["fact_key"].startswith("artist:"):
                    artists=[a for a in state["artists"] if a.casefold()!=row["label"].casefold()]
                    if tool=="correct_memory":
                        ensure(args.replacement.strip(),"invalid_artist")
                        artists.append(args.replacement.strip())
                    state=memory_action(state,{"action":"artists","artists":artists})
                elif tool=="delete_memory":
                    state=memory_action(state,{"action":"undo","key":row["fact_key"][5:]})
                else:
                    # Do not manufacture a feedback observation or alter ranking metrics.
                    raise ApiError("correct_artist_or_delete_feedback",422)
            save(db,workspace,state)
            sync(db,workspace,state,source="mcp")
            result={"status":"ok","changed":True}
        audit(db,workspace,tool,len(result.get("memory_data",[])))
        return result
