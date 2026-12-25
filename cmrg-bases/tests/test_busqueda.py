"""Búsqueda de Compras MX contra una página simulada que responde lento, como el portal real."""
from __future__ import annotations

import asyncio
import json

import pytest

from cmrg_bases import busqueda as b
from cmrg_bases.clasificacion import Clasificador
from cmrg_bases.config import cargar
from cmrg_bases.navegador import Limitador, PoolNavegador

from .conftest import RAIZ

pytestmark = pytest.mark.navegador
API = "https://comprasmx.buengobierno.gob.mx/whitney/sitiopublico/expedientes"
# La consulta general, al llegar, pinta la tabla y borra el filtro: igual que el portal.
PAGINA = """<!doctype html><meta charset=utf-8>
<div><label>Entidad Federativa</label><p-multiselect style="display:block"><span class="p-multiselect-label">&nbsp;</span></p-multiselect></div>
<ul id=o hidden><li role=option>COLIMA</li><li role=option>JALISCO</li></ul><button id=b>Buscar</button>
<table><thead><tr></tr></thead><tbody></tbody></table><script>
const C=['Núm.','Número de identificación','Nombre','Siglas dependencia o entidad','Estatus','Carácter','Tipo de publicación','Fecha de presentación y apertura de proposiciones'];
const q=s=>document.querySelector(s), L=q('.p-multiselect-label'); let sel=[];
q('thead tr').innerHTML=C.map(c=>`<th>${c}</th>`).join('');
async function pedir(ids){const r=await fetch('%s',{method:'POST',body:JSON.stringify({id_entidad_federativa:ids})});
 const d=await r.json(); q('tbody').innerHTML=d.data[0].registros.map((x,i)=>`<tr><td>${i}</td><td>${x.numero_procedimiento}</td>${'<td>x</td>'.repeat(6)}</tr>`).join('');
 if(!ids.length){sel=[];L.textContent='\u00a0'}}
q('p-multiselect').onclick=()=>q('#o').hidden=false;
document.querySelectorAll('li').forEach((l,i)=>l.onclick=()=>{sel=[i+1];L.textContent=l.textContent;q('#o').hidden=true});
q('#b').onclick=()=>pedir(sel); setTimeout(()=>pedir([]),%d);</script>"""


@pytest.mark.parametrize("numeros", [["COL-1", "COL-2"], []])
def test_portal_lento_no_mezcla_entidades(numeros):
    s = cargar(RAIZ / "config" / "settings.yaml")

    async def api(route):
        filtro = json.loads(route.request.post_data)["id_entidad_federativa"]
        await asyncio.sleep(1.5)
        lista = numeros if filtro else ["GTO-1", "OAX-2", "SON-3"]
        await route.fulfill(json={"data": [{"registros": [{"numero_procedimiento": n} for n in lista]}]})

    async def correr():
        async with PoolNavegador() as pool, pool.contexto(visible=False) as ctx:
            page = await ctx.new_page()
            page.set_default_timeout(15000)
            await page.route("**/sitiopublico/", lambda r: r.fulfill(
                body=PAGINA % (API, 900), content_type="text/html"))
            await page.route(API, api)
            return await b._buscar_comprasmx(page, s.portal("comprasmx"), "COL", Clasificador(s.clasificacion), Limitador(0))

    assert [h.numero for h in asyncio.run(correr())] == numeros
