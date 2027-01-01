"""Internal, optional TCP adapter for an isolated, temporary Siraj store."""
import os
from urllib.parse import urlsplit

ALLOWED={'GET','SET','DEL','EXPIRE','HGET','HGETALL','HSET','HEXISTS','HDEL','HMGET','HINCRBY','INCRBY','MGET','ZINCRBY','ZREVRANGE'}

def run(redis, args):
    command,*params=map(str,args)
    if command not in ALLOWED or not params: raise ValueError('Unsupported temporary store operation')
    keys=params if command in {'MGET','DEL'} else params[:1]
    if not all(key.startswith('siraj:') for key in keys): raise ValueError('Unexpected temporary store namespace')
    reply=redis.execute_command(command,*params)
    if command=='SET': return 'OK' if reply else None
    if command in {'EXPIRE','HEXISTS'}: return int(reply)
    if command=='HGETALL': return [x for pair in reply.items() for x in pair]
    if command=='ZREVRANGE' and 'WITHSCORES' in params[1:]:
        # redis-py raw execute_command returns flat RESP2 data; typed invocations may pair it.
        return [x for pair in reply for x in pair] if reply and isinstance(reply[0],tuple) else reply
    return reply

def configured_client(url):
    if not url: return None
    from redis import Redis
    parsed = urlsplit(url)
    if parsed.scheme not in ("redis", "rediss") or not parsed.hostname or not parsed.hostname.endswith(".railway.internal") or not parsed.password:
        raise RuntimeError("Temporary Redis requires an authenticated private Railway endpoint")
    return Redis.from_url(url, protocol=2, decode_responses=True, socket_timeout=4, socket_connect_timeout=3, health_check_interval=0, max_connections=12)
