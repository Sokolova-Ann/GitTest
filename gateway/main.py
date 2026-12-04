import os
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
import httpx

app = FastAPI(title="API Gateway", docs_url=None)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

SERVICES = {
    "catalog": os.getenv("CATALOG_URL", "http://127.0.0.1:8001"),
    "rooms": os.getenv("ROOM_URL", "http://127.0.0.1:8002")
}

@app.api_route("/{service}/{path:path}", methods=["GET", "POST", "PUT", "DELETE"])
async def gateway(service: str, path: str, request: Request):
    if service not in SERVICES:
        return JSONResponse(status_code=404, content={"error": "Service not found"})
        
    target_url = f"{SERVICES[service]}/{path}"
    aliases = {"username":"user_id", "owner_username":"owner_id", "friend_username":"friend_email", "film_code":"film_id", "room_code_ref":"room_id"}
    from urllib.parse import urlencode
    params = [(aliases.get(k,k) if not path.startswith("by-code/") else k,v) for k,v in request.query_params.multi_items()]
    if params: target_url += "?" + urlencode(params)
    
    try:
        async with httpx.AsyncClient() as client:
            body = await request.body()
            response = await client.request(
                method=request.method,
                url=target_url,
                headers={k:v for k,v in request.headers.items() if k.lower() not in {"host", "content-length", "connection", "transfer-encoding"}},
                content=body,
                timeout=10.0  # Добавили таймаут
            )
            
        # Безопасный возврат (не падаем, если пришел не JSON)
        try:
            content = response.json()
        except:
            content = {"detail": response.text}
            
        return JSONResponse(status_code=response.status_code, content=content)
        
    except Exception as e:
        print(f"Ошибка шлюза: {e}")
        return JSONResponse(status_code=500, content={"error": f"Gateway error: {str(e)}"})
# Unified OpenAPI: namespace component references to avoid schema collisions.
from fastapi.openapi.docs import get_swagger_ui_html
import copy

async def combined_schema():
    result = {"openapi":"3.1.0","info":{"title":"СмотримВместе — API","version":"2.0"},"paths":{},"components":{}}
    def rewrite(value, prefix):
        if isinstance(value, dict): return {k: rewrite(v,prefix) for k,v in value.items()}
        if isinstance(value,list): return [rewrite(v,prefix) for v in value]
        if isinstance(value,str) and value.startswith('#/components/'):
            head,name=value.rsplit('/',1); return head+'/'+prefix+'_'+name
        return value
    async with httpx.AsyncClient(timeout=10) as client:
        for prefix,url in SERVICES.items():
            response=await client.get(url+'/openapi.json'); response.raise_for_status()
            schema=rewrite(response.json(),prefix)
            for path,operations in schema['paths'].items():
                for method,op in operations.items():
                    if isinstance(op,dict) and method in ('get','post','put','delete','patch'):
                        op['tags']=[prefix+' / '+path.split('/')[1]]
                        op['operationId']=prefix+'_'+op.get('operationId',method+path)
                names = {"user_id":"username", "owner_id":"owner_username", "friend_id":"friend_username", "friend_email":"friend_username", "film_id":"film_code", "room_id":"room_code"}
                if path.startswith('/by-code/'): names = {}
                for op in operations.values():
                    if not isinstance(op,dict): continue
                    for param in op.get('parameters',[]):
                        old = param['name']; new = names.get(old,old)
                        if old == 'room_id' and param['in']=='query': new='room_code_ref'
                        param['name']=new
                        if old != new: param['description']='Введите читаемый код или логин; внутренний ID также поддерживается.'
                for old,new in names.items(): path=path.replace('{'+old+'}','{'+new+'}')
                result['paths']['/'+prefix+path]=operations
            for section,entries in schema.get('components',{}).items():
                if prefix == 'catalog' and section == 'schemas' and 'AuthRequest' in entries:
                    auth = entries['AuthRequest']; auth['properties'].pop('email',None)
                    auth['required'] = ['username','password']
                    auth['properties']['username'] = {'type':'string','pattern':'^[a-zA-Z0-9_]{3,32}$','title':'Username','example':'testuser1'}
                result['components'].setdefault(section,{}).update({prefix+'_'+k:v for k,v in entries.items()})
    return result

@app.get('/unified-openapi.json', include_in_schema=False)
async def unified_openapi():
    return await combined_schema()

@app.get('/docs', include_in_schema=False)
@app.get('/api-docs', include_in_schema=False)
async def unified_docs():
    return get_swagger_ui_html(openapi_url='/unified-openapi.json',title='СмотримВместе — Swagger')
