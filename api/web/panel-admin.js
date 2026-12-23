const API_BASE=window.location.origin;
const HEADERS={'X-Emp-Id': localStorage.getItem('lm-emp-id') || localStorage.getItem('empId') || '1','Content-Type':'application/json'};

/* ==========================================
   GLOBAL STATE
   ========================================== */
let DB_ZONAS=[], DB_PEDIDOS=[], DB_CHOFERES=[], DB_VEHICULOS=[], DB_CLIENTES=[], DB_FACTURAS=[], DB_PAGOS=[], DB_USUARIOS=[], DB_SAAS=[];
let pedidosChart,revenueChart,dashboardMap,rutasMap,mrrChart,usageChart,cancelChart;

/* ==========================================
   NAVIGATION
   ========================================== */
document.querySelectorAll('.nav-item[data-section]').forEach(item=>{
  item.addEventListener('click',function(){
    const sec=this.getAttribute('data-section');
    document.querySelectorAll('.section').forEach(s=>s.classList.remove('active'));
    document.querySelectorAll('.nav-item').forEach(n=>n.classList.remove('active'));
    document.getElementById('section-'+sec).classList.add('active');
    this.classList.add('active');
    if(sec==='rutas') setTimeout(initRutasMap,100);
  });
});

/* Sidebar toggle */
function toggleSidebar(){
  const sb=document.getElementById('sidebar');
  const mc=document.getElementById('mainContent');
  if(sb){sb.classList.toggle('collapsed');}
  if(mc){mc.classList.toggle('expanded');}
}

/* Pedidos filter */
let pedStatusFilter='';
function filterPedidos(status){
  pedStatusFilter=status;
  const sel=document.getElementById('pedStatusFilter');if(sel)sel.value=status;
  renderPedidos();
}

/* ==========================================
   HELPERS
   ========================================== */
function statusBadge(s){
  const c={pendiente:'badge-warning',transito:'badge-info',en_ruta:'badge-info',asignado:'badge-info',entregado:'badge-success',cancelado:'badge-danger',fallido:'badge-danger',activo:'badge-success',inactivo:'badge-gray',mantenimiento:'badge-warning',timbrada:'badge-success',completado:'badge-success',fallido_pago:'badge-danger',timbrando:'badge-info',borrador:'badge-gray'};
  return '<span class="badge '+(c[s]||'badge-gray')+'">'+escHtml(s)+'</span>';
}
function planBadge(p){
  const c={Starter:'badge-gray',Pro:'badge-info',Enterprise:'badge-warning',admin:'badge-warning',operacion:'badge-info',chofer:'badge-success',cliente:'badge-gray'};
  return '<span class="badge '+(c[p]||'badge-gray')+'">'+escHtml(p)+'</span>';
}
function safeColor(c,def){return /^#[0-9a-fA-F]{3,8}$/.test(String(c||''))?c:(def||'#6366f1');}
function parseFecha(v){
  if(!v)return null;
  const t=String(v);
  // Fechas sin zona de la BD (SQLite/columnas TEXT) estan en UTC.
  const d=/^\d{4}-\d{2}-\d{2}([ T]\d{2}:\d{2}(:\d{2})?(\.\d+)?)?$/.test(t)?new Date(t.replace(' ','T')+(t.length>10?'Z':'T00:00:00')):new Date(t);
  return isNaN(d.getTime())?null:d;
}
function fechaLocalISO(v){const d=parseFecha(v);if(!d)return '';const z=new Date(d.getTime()-d.getTimezoneOffset()*60000);return z.toISOString().slice(0,10);}
function jsArg(v){return escHtml(JSON.stringify(String(v==null?'':v)));}
function formatCurrency(v){return '$'+(parseFloat(v)||0).toLocaleString('es-MX',{minimumFractionDigits:0,maximumFractionDigits:0})}
function getTheme(){try{return typeof ThemeManager!=='undefined'?ThemeManager.get():'dark';}catch(e){return 'dark';}}
function openModal(id){const m=document.getElementById(id);if(m)m.classList.add('show')}
function closeModal(id){const m=document.getElementById(id);if(m)m.classList.remove('show')}
function showToast(msg,type){
  const c=document.querySelector('.toast-container');if(!c)return;
  const t=document.createElement('div');t.className='toast toast-'+(type||'info');t.innerHTML='<i class="fas fa-'+(type==='success'?'check-circle':type==='error'?'exclamation-circle':'info-circle')+'"></i> '+escHtml(msg);
  c.appendChild(t);setTimeout(()=>t.remove(),3000);
}

/* ==========================================
   API CALLS
   ========================================== */
function apiGet(path){return fetch(API_BASE+path,{headers:HEADERS}).then(r=>r.json()).catch(e=>({success:false,data:[],error:e.message}))}
function apiPost(path,data){return fetch(API_BASE+path,{method:'POST',headers:HEADERS,body:JSON.stringify(data)}).then(r=>r.json()).catch(e=>({success:false,error:e.message}))}
function apiPut(path,data){return fetch(API_BASE+path,{method:'PUT',headers:HEADERS,body:JSON.stringify(data)}).then(r=>r.json()).catch(e=>({success:false,error:e.message}))}
function apiDelete(path){return fetch(API_BASE+path,{method:'DELETE',headers:HEADERS}).then(r=>r.json()).catch(e=>({success:false,error:e.message}))}

/* ==========================================
   DASHBOARD
   ========================================== */
function deltaTxt(act,ant,sufijo){
  act=Number(act||0);ant=Number(ant||0);
  if(!ant&&!act)return {txt:'Sin movimiento en el periodo anterior',cls:'var(--text-muted)'};
  if(!ant)return {txt:'Nuevo vs periodo anterior',cls:'var(--success)'};
  const pct=Math.round((act-ant)*100/ant);
  return {txt:(pct>=0?'+':'')+pct+'% vs periodo anterior'+(sufijo||''),cls:pct>=0?'var(--success)':'var(--danger)'};
}
function setSub(id,txt,color){const e=document.getElementById(id);if(e){e.textContent=txt;e.style.color=color||'var(--text-muted)';}}
function loadDashboard(){
  const periodo=(document.getElementById('dash-periodo')||{}).value||'hoy';
  apiGet(`/api/dashboard/${HEADERS['X-Emp-Id']}?periodo=${encodeURIComponent(periodo)}`).then(res=>{
    if(!res.success||!res.data)return;
    const d=res.data;
    const el=id=>document.getElementById(id);
    if(el('kpi-pedidos'))el('kpi-pedidos').textContent=d.PEDIDOS_PERIODO||0;
    if(el('kpi-entregas'))el('kpi-entregas').textContent=d.ENTREGAS_PERIODO||0;
    if(el('kpi-fallidos'))el('kpi-fallidos').textContent=d.FALLIDOS_PERIODO||0;
    if(el('kpi-revenue'))el('kpi-revenue').textContent=formatCurrency(d.INGRESOS_PERIODO||0);
    if(el('kpi-choferes'))el('kpi-choferes').textContent=d.CHOFERES_ACTIVOS||0;
    if(el('kpi-tiempo'))el('kpi-tiempo').textContent=(d.TIEMPO_PROMEDIO_MIN!=null)?Math.round(d.TIEMPO_PROMEDIO_MIN)+'m':'--';
    let x=deltaTxt(d.PEDIDOS_PERIODO,d.PEDIDOS_PERIODO_ANTERIOR);setSub('kpi-pedidos-sub',x.txt,x.cls);
    const intentos=(d.ENTREGAS_PERIODO||0)+(d.FALLIDOS_PERIODO||0);
    setSub('kpi-entregas-sub',intentos?(d.TASA_EXITO_PERIODO+'% exitosa'):'Sin intentos de entrega',intentos?'var(--success)':'');
    setSub('kpi-fallidos-sub',intentos?(Math.round((d.FALLIDOS_PERIODO||0)*1000/intentos)/10+'% fallo'):'Sin fallos registrados',intentos&&d.FALLIDOS_PERIODO?'var(--danger)':'');
    x=deltaTxt(d.INGRESOS_PERIODO,d.INGRESOS_PERIODO_ANTERIOR);setSub('kpi-revenue-sub',x.txt,x.cls);
    setSub('kpi-choferes-sub','de '+(d.CHOFERES_TOTAL||0)+' registrados','var(--text-secondary)');
    if(d.TIEMPO_PROMEDIO_MIN!=null&&d.TIEMPO_PROMEDIO_MIN_ANTERIOR!=null){
      const diff=Math.round(d.TIEMPO_PROMEDIO_MIN-d.TIEMPO_PROMEDIO_MIN_ANTERIOR);
      setSub('kpi-tiempo-sub',(diff>0?'+':'')+diff+' min vs periodo anterior',diff<=0?'var(--success)':'var(--danger)');
    }else setSub('kpi-tiempo-sub',d.TIEMPO_PROMEDIO_MIN!=null?'Recoleccion a entrega':'Sin entregas con tiempo registrado');
  }).catch(()=>{});

  // Contadores de la seccion Pedidos
  apiGet('/api/pedidos').then(res=>{
    if(!res.data)return;
    DB_PEDIDOS=res.data;
    const el=id=>document.getElementById(id);
    const st=p=>(p.PED_ESTADO||'').toUpperCase();
    if(el('ped-total'))el('ped-total').textContent=DB_PEDIDOS.length;
    if(el('ped-pendiente'))el('ped-pendiente').textContent=DB_PEDIDOS.filter(p=>st(p)==='PENDIENTE').length;
    if(el('ped-transito'))el('ped-transito').textContent=DB_PEDIDOS.filter(p=>st(p)==='EN_RUTA').length;
    if(el('ped-entregado'))el('ped-entregado').textContent=DB_PEDIDOS.filter(p=>st(p)==='ENTREGADO').length;
  }).catch(()=>{});
}

/* ==========================================
   PEDIDOS
   ========================================== */
function renderPedidos(){
  apiGet('/api/pedidos?limite=500').then(res=>{
    if(!res.data)return;
    DB_PEDIDOS=res.data;
    const st=p=>(p.PED_ESTADO||'').toUpperCase();
    const cnt=id=>document.getElementById(id);
    if(cnt('ped-total'))cnt('ped-total').textContent=DB_PEDIDOS.length;
    if(cnt('ped-pendiente'))cnt('ped-pendiente').textContent=DB_PEDIDOS.filter(p=>st(p)==='PENDIENTE').length;
    if(cnt('ped-transito'))cnt('ped-transito').textContent=DB_PEDIDOS.filter(p=>st(p)==='EN_RUTA').length;
    if(cnt('ped-entregado'))cnt('ped-entregado').textContent=DB_PEDIDOS.filter(p=>st(p)==='ENTREGADO').length;
    if(cnt('ped-cancelado'))cnt('ped-cancelado').textContent=DB_PEDIDOS.filter(p=>st(p)==='CANCELADO').length;
    const q=((document.getElementById('pedSearch')||{}).value||'').toLowerCase().trim();
    const cli=(document.getElementById('pedClienteFilter')||{}).value||'';
    const fecha=(document.getElementById('pedDateFilter')||{}).value||'';
    let filtered=DB_PEDIDOS.filter(p=>st(p)!=='ELIMINADO');
    if(pedStatusFilter)filtered=filtered.filter(p=>st(p)===pedStatusFilter.toUpperCase());
    if(cli)filtered=filtered.filter(p=>String(p.CLI_ID||'')===cli);
    if(fecha)filtered=filtered.filter(p=>fechaLocalISO(p.PED_FECHA_PEDIDO)===fecha);
    if(q)filtered=filtered.filter(p=>[p.PED_NUMERO,p.PED_CLIENTE_NOMBRE,p.PED_DESTINO_DIR,p.PED_DESTINO_COL,p.CHOFER_ASIGNADO].some(v=>String(v||'').toLowerCase().includes(q)));
    const countEl=document.getElementById('pedidosCount');
    if(countEl)countEl.textContent=filtered.length+' registros';
    const tbody=document.getElementById('pedidosTableBody');
    if(!tbody)return;
    if(!filtered.length){tbody.innerHTML='<tr><td colspan="8" style="text-align:center;padding:24px;color:var(--text-muted);font-size:12px;">No hay pedidos con estos filtros</td></tr>';return;}
    tbody.innerHTML=filtered.slice(0,100).map(p=>{
      const id=Number(p.PED_ID||p.id);
      const folio=escHtml(p.PED_NUMERO||'PED-'+id);
      const cliente=escHtml(p.PED_CLIENTE_NOMBRE||'-');
      const destino=escHtml(p.PED_DESTINO_DIR||'-');
      const chofer=escHtml(p.CHOFER_ASIGNADO||'-');
      const estado=(p.PED_ESTADO||'pendiente').toLowerCase();
      const fd=parseFecha(p.PED_FECHA_PEDIDO);const fecha=fd?fd.toLocaleDateString():'-';
      const total=p.PED_COSTO_TOTAL||0;
      const cancelable=['ENTREGADO','CANCELADO','ELIMINADO'].indexOf(st(p))===-1;
      return '<tr>'+
        '<td style="font-weight:500;color:var(--accent);">'+folio+'</td>'+
        '<td>'+cliente+'</td>'+
        '<td style="max-width:200px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">'+destino+'</td>'+
        '<td>'+chofer+'</td>'+
        '<td>'+statusBadge(estado)+'</td>'+
        '<td>'+fecha+'</td>'+
        '<td style="font-weight:500;">'+formatCurrency(total)+'</td>'+
        '<td><div style="display:flex;gap:4px;">'+
          '<button class="btn btn-ghost btn-sm" onclick="verPedido('+id+')" title="Ver"><i class="fas fa-eye" style="font-size:10px;"></i></button>'+
          '<button class="btn btn-ghost btn-sm" onclick="generarTrackingLink('+id+')" title="Link de seguimiento para el cliente"><i class="fas fa-link" style="font-size:10px;"></i></button>'+
          (cancelable?'<button class="btn btn-ghost btn-sm" onclick="abrirCancelarPedido('+id+')" title="Cancelar" style="color:var(--warning);"><i class="fas fa-ban" style="font-size:10px;"></i></button>':'')+
          '<button class="btn btn-ghost btn-sm" onclick="eliminarPedido('+id+')" title="Eliminar" style="color:var(--danger,#ef4444);"><i class="fas fa-trash" style="font-size:10px;"></i></button>'+
        '</div></td></tr>';
    }).join('');
  }).catch(()=>showToast('Error cargando pedidos','error'));
}

function verPedido(id){
  const p=DB_PEDIDOS.find(x=>(x.PED_ID||x.id)==id);
  if(!p)return;
  const el=document.getElementById('pedidoDetalleContent');
  if(!el)return;
  el.innerHTML=
    '<div style="display:grid;grid-template-columns:1fr 1fr;gap:16px;">'+
    '<div><label style="font-size:11px;color:var(--text-muted);text-transform:uppercase;">Folio</label><div style="font-size:14px;font-weight:600;color:var(--accent);">'+escHtml(p.PED_NUMERO||'PED-'+p.PED_ID)+'</div></div>'+
    '<div><label style="font-size:11px;color:var(--text-muted);text-transform:uppercase;">Estado</label><div>'+statusBadge((p.PED_ESTADO||'pendiente').toLowerCase())+'</div></div>'+
    '<div><label style="font-size:11px;color:var(--text-muted);text-transform:uppercase;">Cliente</label><div style="font-size:14px;">'+escHtml(p.PED_CLIENTE_NOMBRE||'-')+'</div></div>'+
    '<div><label style="font-size:11px;color:var(--text-muted);text-transform:uppercase;">Telefono</label><div style="font-size:14px;">'+escHtml(p.PED_CLIENTE_TELEFONO||'-')+'</div></div>'+
    '<div><label style="font-size:11px;color:var(--text-muted);text-transform:uppercase;">Origen</label><div style="font-size:14px;">'+escHtml(p.PED_ORIGEN_DIR||'-')+'</div></div>'+
    '<div><label style="font-size:11px;color:var(--text-muted);text-transform:uppercase;">Destino</label><div style="font-size:14px;">'+escHtml(p.PED_DESTINO_DIR||'-')+'</div></div>'+
    '<div><label style="font-size:11px;color:var(--text-muted);text-transform:uppercase;">Colonia Destino</label><div style="font-size:14px;">'+escHtml(p.PED_DESTINO_COL||'-')+'</div></div>'+
    '<div><label style="font-size:11px;color:var(--text-muted);text-transform:uppercase;">CP Destino</label><div style="font-size:14px;">'+escHtml(p.PED_DESTINO_CP||'-')+'</div></div>'+
    '<div><label style="font-size:11px;color:var(--text-muted);text-transform:uppercase;">Ciudad</label><div style="font-size:14px;">'+escHtml(p.PED_DESTINO_CIUDAD||'-')+'</div></div>'+
    '<div><label style="font-size:11px;color:var(--text-muted);text-transform:uppercase;">Estado Destino</label><div style="font-size:14px;">'+escHtml(p.PED_DESTINO_ESTADO||'-')+'</div></div>'+
    '<div><label style="font-size:11px;color:var(--text-muted);text-transform:uppercase;">Chofer</label><div style="font-size:14px;">'+escHtml(p.CHOFER_ASIGNADO||'Sin asignar')+'</div></div>'+
    '<div><label style="font-size:11px;color:var(--text-muted);text-transform:uppercase;">Vehiculo</label><div style="font-size:14px;">'+escHtml(p.UNIDAD_ASIGNADA||'-')+'</div></div>'+
    '<div><label style="font-size:11px;color:var(--text-muted);text-transform:uppercase;">Bultos</label><div style="font-size:14px;">'+escHtml(p.PED_BULTOS||1)+'</div></div>'+
    '<div><label style="font-size:11px;color:var(--text-muted);text-transform:uppercase;">Peso (kg)</label><div style="font-size:14px;">'+escHtml(p.PED_PESO_KG||0)+'</div></div>'+
    '<div><label style="font-size:11px;color:var(--text-muted);text-transform:uppercase;">Costo Envio</label><div style="font-size:14px;font-weight:600;">'+formatCurrency(p.PED_COSTO_ENVIO||0)+'</div></div>'+
    '<div><label style="font-size:11px;color:var(--text-muted);text-transform:uppercase;">Costo Total</label><div style="font-size:14px;font-weight:600;">'+formatCurrency(p.PED_COSTO_TOTAL||0)+'</div></div>'+
    '<div><label style="font-size:11px;color:var(--text-muted);text-transform:uppercase;">Forma de Pago</label><div style="font-size:14px;">'+escHtml(p.PED_FORMA_PAGO||'-')+'</div></div>'+
    '<div><label style="font-size:11px;color:var(--text-muted);text-transform:uppercase;">Prioridad</label><div style="font-size:14px;">'+escHtml(p.PED_PRIORIDAD||'NORMAL')+'</div></div>'+
    '<div><label style="font-size:11px;color:var(--text-muted);text-transform:uppercase;">Fecha Pedido</label><div style="font-size:14px;">'+(p.PED_FECHA_PEDIDO?new Date(p.PED_FECHA_PEDIDO).toLocaleString():'-')+'</div></div>'+
    '<div><label style="font-size:11px;color:var(--text-muted);text-transform:uppercase;">Referencia</label><div style="font-size:14px;">'+escHtml(p.PED_REFERENCIA||'-')+'</div></div>'+
    '<div style="grid-column:span 2;"><label style="font-size:11px;color:var(--text-muted);text-transform:uppercase;">Descripcion</label><div style="font-size:14px;">'+escHtml(p.PED_DESCRIPCION||p.PED_INSTRUCCIONES||'Sin descripcion')+'</div></div>'+
    '<div style="grid-column:span 2;display:flex;gap:8px;margin-top:8px;"><button class="btn btn-ghost btn-sm" onclick="generarTrackingLink('+Number(p.PED_ID)+')"><i class="fas fa-link"></i> Link de seguimiento</button></div>'+
    '</div>';
  openModal('modalDetallePedido');
}

function eliminarPedido(id){
  if(!confirm('Eliminar pedido #'+id+'?'))return;
  apiDelete('/api/pedidos/'+id).then(res=>{
    if(res.success){showToast('Pedido eliminado','success');renderPedidos();}
    else showToast(res.error||'Error al eliminar','error');
  });
}

/* ==========================================
   CHOFERES
   ========================================== */
function renderChoferes(){
  apiGet('/api/choferes').then(res=>{
    if(!res.data)return;
    DB_CHOFERES=res.data;
    const tbody=document.getElementById('choferesTableBody');
    if(!tbody)return;
    const activos=DB_CHOFERES.filter(c=>(c.CHO_ESTATUS||c.CHO_ESTADO||c.estado||'ACTIVO')==='ACTIVO').length;
    const inactivos=DB_CHOFERES.length-activos;
    const el=id=>document.getElementById(id);
    if(el('ch-activos'))el('ch-activos').textContent=activos;
    if(el('ch-inactivos'))el('ch-inactivos').textContent=inactivos;

    tbody.innerHTML=DB_CHOFERES.map(c=>{
      const id=c.CHO_ID||c.CHF_ID||c.id;
      const nombre=(c.CHO_NOMBRE||c.CHF_NOMBRE||c.nombre||'');
      const apellido=c.CHO_APELLIDO||c.CHF_APELLIDO||c.apellido||'';
      const full=(nombre+' '+apellido).trim()||'-';
      const tel=c.CHO_TELEFONO||c.CHF_TELEFONO||c.telefono||'-';
      const vehObj=DB_VEHICULOS.find(v=>String(v.VEH_ID)===String(c.CHO_VEH_ID||''));
      const veh=vehObj?((vehObj.VEH_UNIDAD||vehObj.VEH_PLACAS||'')+(vehObj.VEH_PLACAS&&vehObj.VEH_UNIDAD!==vehObj.VEH_PLACAS?' ('+vehObj.VEH_PLACAS+')':'')):'-';
      const estado=(c.CHO_ESTATUS||c.CHF_ESTADO||c.estado||'ACTIVO');
      const vinculado=!!c.CHO_USU_ID;
      return '<tr>'+
        '<td style="font-weight:500;">'+escHtml(full)+(vinculado?' <i class="fas fa-user-check" title="Con cuenta de acceso" style="font-size:10px;color:var(--success);"></i>':'')+'</td>'+
        '<td>'+escHtml(tel)+'</td>'+
        '<td>'+escHtml(veh)+'</td>'+
        '<td>'+statusBadge(estado.toLowerCase())+'</td>'+
        '<td><div style="display:flex;gap:4px;">'+
          '<button class="btn btn-ghost btn-sm" onclick="editarChofer('+Number(id)+')" title="Editar"><i class="fas fa-pen" style="font-size:10px;"></i></button>'+
          '<button class="btn btn-ghost btn-sm" onclick="abrirLinkUsuario('+Number(id)+')" title="'+(vinculado?'Cambiar cuenta de acceso':'Vincular cuenta de acceso')+'"><i class="fas fa-link" style="font-size:10px;"></i></button>'+
          '<button class="btn btn-ghost btn-sm" onclick="eliminarChofer('+Number(id)+','+jsArg(full)+')" title="Eliminar" style="color:var(--danger,#ef4444);"><i class="fas fa-trash" style="font-size:10px;"></i></button>'+
        '</div></td></tr>';
    }).join('');
  }).catch(()=>showToast('Error cargando choferes','error'));
}

function editarChofer(id){
  const c=DB_CHOFERES.find(x=>(x.CHO_ID||x.CHF_ID||x.id)==id);
  if(!c)return showToast('Chofer no encontrado','error');
  const modal=document.getElementById('modalNuevoChofer');
  if(!modal)return showToast('Modal no encontrado','error');
  const inputs=modal.querySelectorAll('input,select');
  llenarSelectVehiculos(c.CHO_VEH_ID);
  inputs[0].value=c.CHO_NOMBRE||'';
  inputs[1].value=c.CHO_TELEFONO||'';
  inputs[2].value=c.CHO_LICENCIA||'';
  inputs[4].value=c.CHO_EMAIL||'';
  inputs[5].value=(c.CHO_ESTATUS||'ACTIVO')==='ACTIVO'?'Activo':'Inactivo';
  modal.setAttribute('data-editing',id);
  const hdr=modal.querySelector('.modal-header h3');
  if(hdr)hdr.textContent='Editar Chofer';
  const btn=modal.querySelector('.modal-footer .btn-primary');
  if(btn)btn.innerHTML='<i class="fas fa-save" style="font-size:10px;"></i> Actualizar';
  openModal('modalNuevoChofer');
}

function saveChofer(){
  const modal=document.getElementById('modalNuevoChofer');
  if(!modal)return;
  const inputs=modal.querySelectorAll('input,select');
  const nombre=inputs[0].value.trim();
  const telefono=inputs[1].value.trim();
  const licencia=inputs[2].value.trim();
  const email=inputs[4].value.trim();
  const estatus=inputs[5].value==='Activo'?'ACTIVO':'INACTIVO';
  if(!nombre){showToast('Nombre requerido','error');return;}
  const vehSel=document.getElementById('cho-vehiculo');
  const data={nombre:nombre,telefono:telefono,licencia:licencia,email:email,estatus:estatus,veh_id:vehSel?(vehSel.value||null):null};
  const editingId=modal.getAttribute('data-editing');
  const isEdit=editingId&&editingId!=='';
  const promise=isEdit?apiPut('/api/choferes/'+editingId,data):apiPost('/api/choferes',data);
  promise.then(res=>{
    if(res.success){showToast(isEdit?'Chofer actualizado':'Chofer creado','success');closeModal('modalNuevoChofer');modal.removeAttribute('data-editing');renderChoferes();}
    else showToast(res.error||'Error al guardar','error');
  });
}
function llenarSelectVehiculos(sel){
  const s=document.getElementById('cho-vehiculo');if(!s)return;
  s.innerHTML='<option value="">Sin asignar</option>'+DB_VEHICULOS.map(v=>'<option value="'+Number(v.VEH_ID)+'">'+escHtml((v.VEH_UNIDAD||'')+' '+(v.VEH_PLACAS&&v.VEH_PLACAS!==v.VEH_UNIDAD?v.VEH_PLACAS:'')+' '+(v.VEH_TIPO||''))+'</option>').join('');
  s.value=sel?String(sel):'';
}
function eliminarChofer(id,nombre){
  if(!confirm('Eliminar chofer "'+nombre+'"'))return;
  apiDelete('/api/choferes/'+id).then(res=>{
    if(res.success){showToast('Chofer eliminado','success');renderChoferes();}
    else showToast(res.error||'Error al eliminar','error');
  });
}

/* ==========================================
   VEHICULOS
   ========================================== */
function renderVehiculos(){
  apiGet('/api/vehiculos').then(res=>{
    if(!res.data)return;
    DB_VEHICULOS=res.data;
    const tbody=document.getElementById('vehiculosTableBody');
    if(!tbody)return;

    tbody.innerHTML=DB_VEHICULOS.map(v=>{
      const id=v.VEH_ID||v.id;
      const unidad=v.VEH_UNIDAD||'-';
      const placa=v.VEH_PLACAS||v.VEH_PLACA||'-';
      const tipo=v.VEH_TIPO||v.tipo||'-';
      const marca=v.VEH_MARCA||v.marca||'-';
      const modelo=v.VEH_MODELO||v.modelo||'-';
      const chofer=v.CHOFER_NOMBRE||v.chofer||'-';
      const km=v.VEH_KM||v.km||0;
      const estado=(v.VEH_ESTATUS||v.VEH_ESTADO||v.estado||'DISPONIBLE');
      return '<tr>'+
        '<td style="font-weight:500;color:var(--accent);">'+escHtml(unidad)+'</td>'+
        '<td>'+escHtml(placa)+'</td>'+
        '<td>'+escHtml(tipo)+'</td>'+
        '<td>'+escHtml(marca+' '+modelo)+'</td>'+
        '<td>'+Number(km||0).toLocaleString()+'</td>'+
        '<td>'+statusBadge(estado.toLowerCase())+'</td>'+
        '<td><div style="display:flex;gap:4px;">'+
          '<button class="btn btn-ghost btn-sm" onclick="editarVehiculo('+Number(id)+')" title="Editar"><i class="fas fa-pen" style="font-size:10px;"></i></button>'+
        '</div></td></tr>';
    }).join('');
    if(DB_CHOFERES.some(c=>c.CHO_VEH_ID))renderChoferes();
  }).catch(()=>showToast('Error cargando vehiculos','error'));
}

function editarVehiculo(id){
  const v=DB_VEHICULOS.find(x=>(x.VEH_ID||x.id)==id);
  if(!v)return showToast('Vehiculo no encontrado','error');
  const modal=document.getElementById('modalNuevoVehiculo');
  if(!modal)return;
  const inputs=modal.querySelectorAll('input,select');
  inputs[0].value=v.VEH_PLACAS||v.VEH_PLACA||'';
  inputs[1].value=v.VEH_TIPO||'CAMIONETA';
  inputs[2].value=v.VEH_MARCA||'';
  inputs[3].value=v.VEH_MODELO||'';
  inputs[4].value=v.VEH_ANIO||'';
  inputs[5].value=(v.VEH_ESTATUS||'DISPONIBLE')==='DISPONIBLE'?'Activo':'Mantenimiento';
  modal.setAttribute('data-editing',id);
  const hdr=modal.querySelector('.modal-header h3');
  if(hdr)hdr.textContent='Editar Vehiculo';
  const btn=modal.querySelector('.modal-footer .btn-primary');
  if(btn)btn.innerHTML='<i class="fas fa-save" style="font-size:10px;"></i> Actualizar';
  openModal('modalNuevoVehiculo');
}

function saveVehiculo(){
  const modal=document.getElementById('modalNuevoVehiculo');
  if(!modal)return;
  const inputs=modal.querySelectorAll('input,select');
  const placas=inputs[0].value.trim();
  const tipo=inputs[1].value;
  const marca=inputs[2].value.trim();
  const modelo=inputs[3].value.trim();
  const anio=inputs[4].value.trim();
  const estatus=inputs[5].value==='Activo'?'DISPONIBLE':'MANTENIMIENTO';
  if(!placas){showToast('Placas requeridas','error');return;}
  const data={unidad:placas,placas:placas,tipo:tipo,marca:marca,modelo:modelo,anio:anio,estatus:estatus};
  const editingId=modal.getAttribute('data-editing');
  const isEdit=editingId&&editingId!=='';
  const promise=isEdit?apiPut('/api/vehiculos/'+editingId,data):apiPost('/api/vehiculos',data);
  promise.then(res=>{
    if(res.success){showToast(isEdit?'Vehiculo actualizado':'Vehiculo creado','success');closeModal('modalNuevoVehiculo');modal.removeAttribute('data-editing');renderVehiculos();}
    else showToast(res.error||'Error al guardar','error');
  });
}

/* ==========================================
   CLIENTES
   ========================================== */
function renderClientes(){
  apiGet('/api/clientes').then(res=>{
    if(!res.data)return;
    DB_CLIENTES=res.data;
    const tbody=document.getElementById('clientesTableBody');
    if(!tbody)return;

    tbody.innerHTML=DB_CLIENTES.map(c=>{
      const id=c.CLI_ID||c.id;
      const nombre=escHtml(c.CLI_RAZON_SOCIAL||c.CLI_NOMBRE||c.nombre||c.empresa||'-');
      const contacto=escHtml(c.CLI_CONTACTO||c.contacto||'-');
      const email=escHtml(c.CLI_EMAIL||c.email||'-');
      const tel=escHtml(c.CLI_TELEFONO||c.telefono||'-');
      const estado=(c.CLI_ESTATUS||c.CLI_ESTADO||c.estado||'ACTIVO');
      return '<tr>'+
        '<td style="font-weight:500;">'+nombre+'</td>'+
        '<td>'+contacto+'</td>'+
        '<td>'+email+'</td>'+
        '<td>'+tel+'</td>'+
        '<td>'+statusBadge(estado.toLowerCase())+'</td>'+
        '<td><div style="display:flex;gap:4px;">'+
          '<button class="btn btn-ghost btn-sm" onclick="editarCliente('+Number(id)+')" title="Editar"><i class="fas fa-pen" style="font-size:10px;"></i></button>'+
          '<button class="btn btn-ghost btn-sm" onclick="eliminarCliente('+Number(id)+','+jsArg(c.CLI_RAZON_SOCIAL||c.CLI_NOMBRE||'')+')" title="Eliminar" style="color:var(--danger,#ef4444);"><i class="fas fa-trash" style="font-size:10px;"></i></button>'+
        '</div></td></tr>';
    }).join('');
  }).catch(()=>showToast('Error cargando clientes','error'));
}

function editarCliente(id){
  const c=DB_CLIENTES.find(x=>(x.CLI_ID||x.id)==id);
  if(!c)return showToast('Cliente no encontrado','error');
  const modal=document.getElementById('modalNuevoCliente');
  if(!modal)return;
  const inputs=modal.querySelectorAll('input,select');
  inputs[0].value=c.CLI_RAZON_SOCIAL||c.CLI_NOMBRE||'';
  inputs[1].value=c.CLI_RFC||'';
  inputs[2].value=c.CLI_CONTACTO||'';
  inputs[3].value=c.CLI_EMAIL||'';
  inputs[4].value=c.CLI_TELEFONO||'';
  inputs[5].value=c.CLI_TIPO_CLIENTE||'GENERAL';
  modal.setAttribute('data-editing',id);
  const hdr=modal.querySelector('.modal-header h3');
  if(hdr)hdr.textContent='Editar Cliente';
  const btn=modal.querySelector('.modal-footer .btn-primary');
  if(btn)btn.innerHTML='<i class="fas fa-save" style="font-size:10px;"></i> Actualizar';
  openModal('modalNuevoCliente');
}

function saveCliente(){
  const modal=document.getElementById('modalNuevoCliente');
  if(!modal)return;
  const inputs=modal.querySelectorAll('input,select');
  const razon=inputs[0].value.trim();
  const rfc=inputs[1].value.trim();
  const contacto=inputs[2].value.trim();
  const email=inputs[3].value.trim();
  const telefono=inputs[4].value.trim();
  if(!razon){showToast('Razon social requerida','error');return;}
  const data={razon_social:razon,rfc:rfc,contacto:contacto,email:email,telefono:telefono};
  const editingId=modal.getAttribute('data-editing');
  const isEdit=editingId&&editingId!=='';
  const promise=isEdit?apiPut('/api/clientes/'+editingId,data):apiPost('/api/clientes',data);
  promise.then(res=>{
    if(res.success){showToast(isEdit?'Cliente actualizado':'Cliente creado','success');closeModal('modalNuevoCliente');modal.removeAttribute('data-editing');renderClientes();}
    else showToast(res.error||'Error al guardar','error');
  });
}
function eliminarCliente(id,nombre){
  if(!confirm('Eliminar cliente "'+nombre+'"'))return;
  apiDelete('/api/clientes/'+id).then(res=>{
    if(res.success){showToast('Cliente eliminado','success');renderClientes();}
    else showToast(res.error||'Error al eliminar','error');
  });
}

/* ==========================================
   FACTURAS CFDI
   ========================================== */
function renderCFDI(){
  apiGet(`/api/cfdi/facturas?emp_id=${HEADERS['X-Emp-Id']}`).then(res=>{
    if(!res.data)return;
    DB_FACTURAS=res.data;
    const tbody=document.getElementById('cfdiTableBody');
    const el=id=>document.getElementById(id);

    const timbradas=DB_FACTURAS.filter(f=>(f.CFDI_ESTADO||f.estado||'')==='timbrada').length;
    const pendientes=DB_FACTURAS.filter(f=>(f.CFDI_ESTADO||f.estado||'')==='pendiente').length;
    const canceladas=DB_FACTURAS.filter(f=>(f.CFDI_ESTADO||f.estado||'')==='cancelada').length;
    const totalFac=DB_FACTURAS.filter(f=>(f.CFDI_ESTADO||f.estado||'')==='timbrada').reduce((a,f)=>a+parseFloat(f.CFDI_IMPORTE||f.importe||0),0);

    if(el('cfdi-timbradas'))el('cfdi-timbradas').textContent=timbradas;
    if(el('cfdi-pendientes'))el('cfdi-pendientes').textContent=pendientes;
    if(el('cfdi-canceladas'))el('cfdi-canceladas').textContent=canceladas;
    if(el('cfdi-total'))el('cfdi-total').textContent=formatCurrency(totalFac);

    if(!tbody)return;
    tbody.innerHTML=DB_FACTURAS.slice(0,30).map(f=>{
      const id=f.CFDI_ID||f.id;
      const folio=f.CFDI_FOLIO||f.folio||'FAC-'+id;
      const uuid=(f.CFDI_UUID||f.uuid||'').substring(0,8);
      const cliente=f.CFDI_CLIENTE||f.cliente||'-';
      const rfc=f.CFDI_RFC||f.rfc||'-';
      const importe=f.CFDI_IMPORTE||f.importe||0;
      const fecha=f.CFDI_FECHA||f.fecha||'-';
      const estado=(f.CFDI_ESTADO||f.estado||'pendiente');
      return '<tr>'+
        '<td style="font-weight:500;color:var(--accent);">'+folio+'</td>'+
        '<td style="font-size:11px;font-family:monospace;">'+(uuid||'Sin timbrar')+'</td>'+
        '<td>'+cliente+'</td>'+
        '<td>'+rfc+'</td>'+
        '<td style="font-weight:500;">'+formatCurrency(importe)+'</td>'+
        '<td>'+fecha+'</td>'+
        '<td>'+statusBadge(estado)+'</td>'+
        '<td><div style="display:flex;gap:4px;">'+
          (estado==='pendiente'?'<button class="btn btn-success btn-sm" onclick="timbrarCFDI('+id+')" title="Timbrar"><i class="fas fa-stamp" style="font-size:10px;"></i></button>':'')+
          (estado==='timbrada'?'<button class="btn btn-danger btn-sm" onclick="cancelarCFDI('+id+')" title="Cancelar"><i class="fas fa-ban" style="font-size:10px;"></i></button>':'')+
        '</div></td></tr>';
    }).join('');
  }).catch(()=>showToast('Error cargando facturas','error'));
}

function timbrarCFDI(id){
  apiPost('/api/cfdi/facturas/'+id+'/timbrar',{}).then(res=>{
    if(res.success){showToast('Factura timbrada','success');renderCFDI();}
    else showToast(res.error||'Error al timbrar','error');
  });
}
function cancelarCFDI(id){
  if(!confirm('Cancelar esta factura?'))return;
  apiPost('/api/cfdi/facturas/'+id+'/cancelar',{}).then(res=>{
    if(res.success){showToast('Factura cancelada','success');renderCFDI();}
    else showToast(res.error||'Error al cancelar','error');
  });
}

/* ==========================================
   PAGOS
   ========================================== */
function renderPagos(){
  apiGet('/api/pagos/transacciones').then(res=>{
    if(!res.data)return;
    DB_PAGOS=res.data;
    const tbody=document.getElementById('pagosTableBody');

    const cobrado=DB_PAGOS.filter(p=>(p.TRP_ESTATUS||p.PAG_ESTADO||'')==='PAGADO'||(p.TRP_ESTATUS||'')==='COMPLETADO').reduce((a,p)=>a+parseFloat(p.TRP_MONTO||p.PAG_MONTO||p.monto||0),0);
    const pendiente=DB_PAGOS.filter(p=>(p.TRP_ESTATUS||p.PAG_ESTADO||'')==='PENDIENTE').reduce((a,p)=>a+parseFloat(p.TRP_MONTO||p.PAG_MONTO||p.monto||0),0);
    const el=id=>document.getElementById(id);
    if(el('pag-cobrado'))el('pag-cobrado').textContent=formatCurrency(cobrado);
    if(el('pag-pendiente'))el('pag-pendiente').textContent=formatCurrency(pendiente);

    if(!tbody)return;
    tbody.innerHTML=DB_PAGOS.slice(0,30).map(p=>{
      const id=p.TRP_ID||p.PAG_ID||p.id;
      const cliente=p.CLI_NOMBRE||p.cliente||'-';
      const monto=p.TRP_MONTO||p.PAG_MONTO||p.monto||0;
      const metodo=p.TRP_METODO||p.PAG_METODO||p.metodo||'-';
      const ref=p.TRP_NUM_REFERENCIA||p.PAG_REFERENCIA||p.referencia||'-';
      const fecha=p.TRP_FECHA_REGISTRO||p.PAG_FECHA||p.fecha||'-';
      const estado=(p.TRP_ESTATUS||p.PAG_ESTADO||p.estado||'PENDIENTE');
      return '<tr>'+
        '<td>#'+id+'</td>'+
        '<td>'+cliente+'</td>'+
        '<td style="font-weight:500;">'+formatCurrency(monto)+'</td>'+
        '<td>'+metodo+'</td>'+
        '<td style="font-family:monospace;font-size:11px;">'+ref+'</td>'+
        '<td>'+fecha+'</td>'+
        '<td>'+statusBadge(estado.toLowerCase())+'</td>'+
        '<td><button class="btn btn-ghost btn-sm" onclick="eliminarPago('+id+')" title="Eliminar" style="color:var(--danger,#ef4444);"><i class="fas fa-trash" style="font-size:10px;"></i></button></td>'+
        '</tr>';
    }).join('');
  }).catch(()=>showToast('Error cargando pagos','error'));
}

function eliminarPago(id){
  if(!confirm('Eliminar pago #'+id+'?'))return;
  apiDelete('/api/pagos/transacciones/'+id).then(res=>{
    if(res.success){showToast('Pago eliminado','success');renderPagos();}
    else showToast(res.error||'Error al eliminar','error');
  });
}

/* ==========================================
   SaaS / BILLING
   ========================================== */
let billingData = null;

function loadBilling() {
  // Load current billing state
  apiGet('/api/billing/estado').then(res => {
    if (!res.success || !res.data) return;
    billingData = res.data;
    DB_SAAS = res.data;

    const planName = document.getElementById('billing-plan-name');
    const planPrice = document.getElementById('billing-plan-price');
    const statusDot = document.getElementById('billing-status-dot');
    const statusText = document.getElementById('billing-status-text');
    const fechaInicio = document.getElementById('billing-fecha-inicio');
    const proximoCobro = document.getElementById('billing-proximo-cobro');
    const usoPedidos = document.getElementById('billing-uso-pedidos');
    const usoChoferes = document.getElementById('billing-uso-choferes');
    const usoUsuarios = document.getElementById('billing-uso-usuarios');

    if (planName) planName.textContent = billingData.plan_nombre || 'Starter';
    if (planPrice) planPrice.textContent = formatCurrency(billingData.precio_mensual || 999) + ' MXN/mes';

    if (billingData.suscripcion_activa) {
      if (statusDot) statusDot.style.background = 'var(--success)';
      if (statusText) statusText.textContent = 'Activa';
    } else {
      if (statusDot) statusDot.style.background = 'var(--warning)';
      if (statusText) statusText.textContent = 'Sin suscripcion';
    }

    if (fechaInicio) fechaInicio.textContent = 'Inicio: ' + (billingData.suscripcion_inicio || '--');
    if (proximoCobro) proximoCobro.textContent = 'Total pagado: ' + formatCurrency(billingData.monto_completado || 0);

    // Usage - real data from API
    if (usoPedidos) usoPedidos.textContent = (billingData.pedidos_usados || 0) + '/' + (billingData.limite_pedidos_mes || 500);
    if (usoChoferes) usoChoferes.textContent = (billingData.choferes || 0) + '/' + (billingData.limite_choferes || 10);
    if (usoUsuarios) usoUsuarios.textContent = (billingData.usuarios || 0) + '/' + (billingData.limite_usuarios || 5);
  }).catch(() => {});

  // Load payment history
  apiGet('/api/billing/pagos').then(res => {
    if (!res.success || !res.data) return;
    const tbody = document.getElementById('billingPagosTableBody');
    if (!tbody) return;

    if (res.data.length === 0) {
      tbody.innerHTML = '<tr><td colspan="5" style="text-align:center;color:var(--text-muted);padding:24px;">Sin pagos registrados</td></tr>';
      return;
    }

    tbody.innerHTML = res.data.map(p => {
      const fecha = p.TRP_FECHA_REGISTRO || p.COB_FECHA_COBRO || '-';
      const monto = formatCurrency(p.TRP_MONTO || p.COB_MONTO || 0);
      const metodo = p.TRP_METODO || p.COB_METODO_PAGO || '-';
      const ref = p.TRP_NUM_REFERENCIA || p.COB_REFERENCIA_PAGO || '-';
      const estatus = (p.TRP_ESTATUS || p.COB_ESTATUS || 'PENDIENTE').toLowerCase();
      return '<tr>' +
        '<td>' + escHtml(fecha) + '</td>' +
        '<td style="font-weight:500;color:var(--success);">' + monto + '</td>' +
        '<td>' + escHtml(metodo) + '</td>' +
        '<td>' + escHtml(ref) + '</td>' +
        '<td>' + statusBadge(estatus) + '</td>' +
        '</tr>';
    }).join('');
  }).catch(() => {});

  // Init charts
  initBillingCharts();
}

function selectPlan(planName) {
  if (!confirm('Deseas cambiar al plan ' + planName + '?')) return;

  apiPost('/api/billing/suscripcion', { plan: planName, provider: 'manual' }).then(res => {
    if (res.success) {
      showToast('Plan actualizado a ' + planName, 'success');
      loadBilling();
    } else {
      showToast(res.error || 'Error actualizando plan', 'error');
    }
  }).catch(() => showToast('Error de conexion', 'error'));
}

function cancelarSuscripcion() {
  if (!confirm('Seguro que deseas cancelar tu suscripcion? Se revertira al plan Starter.')) return;

  apiPost('/api/billing/cancelar', {}).then(res => {
    if (res.success) {
      showToast('Suscripcion cancelada', 'success');
      loadBilling();
    } else {
      showToast(res.error || 'Error cancelando', 'error');
    }
  }).catch(() => showToast('Error de conexion', 'error'));
}

function openUpgradeModal() {
  showToast('Selecciona un plan de la lista', 'info');
}

function pagarManual() {
  const monto = prompt('Monto del pago (MXN):');
  if (!monto || isNaN(monto)) return;

  const metodo = prompt('Metodo de pago (EFECTIVO, TRANSFERENCIA, TARJETA):') || 'EFECTIVO';
  const ref = prompt('Referencia (opcional):') || '';

  apiPost('/api/billing/pago', {
    monto: parseFloat(monto),
    metodo: metodo,
    referencia: ref,
    notas: 'Pago manual registrado desde admin'
  }).then(res => {
    if (res.success) {
      showToast('Pago registrado: ' + formatCurrency(monto), 'success');
      loadBilling();
    } else {
      showToast(res.error || 'Error registrando pago', 'error');
    }
  }).catch(() => showToast('Error de conexion', 'error'));
}

function initBillingCharts() {
  const isDark = getTheme() === 'dark';
  const textColor = isDark ? '#9ca3af' : '#6b7280';
  const gridColor = isDark ? 'rgba(75,85,99,0.3)' : 'rgba(209,213,219,0.5)';

  // Get real data from loaded billing state
  const usageData = [
    DB_SAAS?.limites?.pedidos_mes ? Math.round((DB_SAAS.pedidos_usados||0)/DB_SAAS.limites.pedidos_mes*100) : 0,
    DB_SAAS?.limites?.choferes ? Math.round((DB_SAAS.choferes||0)/DB_SAAS.limites.choferes*100) : 0,
    DB_SAAS?.limites?.usuarios ? Math.round((DB_SAAS.usuarios||0)/DB_SAAS.limites.usuarios*100) : 0
  ];
  const revenueData = DB_SAAS?.pagos?.length > 0
    ? DB_SAAS.pagos.slice(-6).map(p => p.monto || 0)
    : [DB_SAAS?.precio_mensual || 0];
  const revenueLabels = DB_SAAS?.pagos?.length > 0
    ? DB_SAAS.pagos.slice(-6).map(p => { const d = new Date(p.fecha); return d.toLocaleString('es-MX',{month:'short'}); })
    : ['Actual'];

  // Usage chart
  const usageCtx = document.getElementById('chartUsageBilling');
  if (usageCtx && typeof Chart !== 'undefined') {
    if (window._usageBillingChart) window._usageBillingChart.destroy();
    window._usageBillingChart = new Chart(usageCtx, {
      type: 'doughnut',
      data: {
        labels: ['Pedidos', 'Choferes', 'Usuarios'],
        datasets: [{
          data: usageData,
          backgroundColor: ['var(--accent)', 'var(--success)', 'var(--warning)'],
          borderWidth: 0
        }]
      },
      options: {
        responsive: true,
        plugins: { legend: { position: 'bottom', labels: { color: textColor, font: { size: 11 } } } }
      }
    });
  }

  // Revenue chart
  const revCtx = document.getElementById('chartRevenueBilling');
  if (revCtx && typeof Chart !== 'undefined') {
    if (window._revBillingChart) window._revBillingChart.destroy();
    window._revBillingChart = new Chart(revCtx, {
      type: 'bar',
      data: {
        labels: revenueLabels,
        datasets: [{
          label: 'Ingresos',
          data: revenueData,
          backgroundColor: 'var(--accent)',
          borderRadius: 4
        }]
      },
      options: {
        responsive: true,
        scales: {
          y: { beginAtZero: true, ticks: { color: textColor, font: { size: 10 } }, grid: { color: gridColor } },
          x: { ticks: { color: textColor, font: { size: 10 } }, grid: { display: false } }
        },
        plugins: { legend: { display: false } }
      }
    });
  }
}

/* ==========================================
   USUARIOS
   ========================================== */
function renderUsuarios(){
  apiGet('/api/usuarios').then(res=>{
    if(!res.data)return;
    DB_USUARIOS=res.data;
    const tbody=document.getElementById('usuariosTableBody');
    if(!tbody)return;

    tbody.innerHTML=DB_USUARIOS.map(u=>{
      const id=u.USU_ID||u.id;
      const nombre=u.USU_NOMBRE||u.nombre||'-';
      const usuario=u.USU_USUARIO||u.usuario||'-';
      const rol=u.USU_ROL||u.rol||'-';
      const email=u.USU_EMAIL||u.email||'-';
      const activo=u.USU_ACTIVO||u.activo||'S';
      return '<tr>'+
        '<td>#'+Number(id)+'</td>'+
        '<td style="font-weight:500;">'+escHtml(nombre)+'</td>'+
        '<td>'+escHtml(usuario)+'</td>'+
        '<td>'+planBadge(rol)+'</td>'+
        '<td>'+escHtml(email)+'</td>'+
        '<td>'+(activo==='S'?statusBadge('activo'):statusBadge('inactivo'))+'</td>'+
        '<td><div style="display:flex;gap:4px;">'+
          '<button class="btn btn-ghost btn-sm" onclick="editarUsuario('+Number(id)+')" title="Editar"><i class="fas fa-pen" style="font-size:10px;"></i></button>'+
          '<button class="btn btn-ghost btn-sm" onclick="eliminarUsuario('+Number(id)+','+jsArg(nombre)+')" title="Eliminar" style="color:var(--danger,#ef4444);"><i class="fas fa-trash" style="font-size:10px;"></i></button>'+
        '</div></td></tr>';
    }).join('');
  }).catch(()=>showToast('Error cargando usuarios','error'));
}

function editarUsuario(id){
  const u=DB_USUARIOS.find(x=>(x.USU_ID||x.id)==id);
  if(!u)return showToast('Usuario no encontrado','error');
  const modal=document.getElementById('modalNuevoUsuario');
  if(!modal)return;
  const inputs=modal.querySelectorAll('input,select');
  inputs[0].value=u.USU_NOMBRE||'';
  inputs[1].value=u.USU_EMAIL||'';
  inputs[2].value=u.USU_ROL||'operacion';
  inputs[4].value='';
  inputs[5].value='';
  modal.setAttribute('data-editing',id);
  const hdr=modal.querySelector('.modal-header h3');
  if(hdr)hdr.textContent='Editar Usuario';
  const btn=modal.querySelector('.modal-footer .btn-primary');
  if(btn)btn.innerHTML='<i class="fas fa-save" style="font-size:10px;"></i> Actualizar';
  openModal('modalNuevoUsuario');
}

function saveUsuario(){
  const modal=document.getElementById('modalNuevoUsuario');
  if(!modal)return;
  const inputs=modal.querySelectorAll('input,select');
  const nombre=inputs[0].value.trim();
  const email=inputs[1].value.trim();
  const rol=inputs[2].value.toLowerCase();
  const password=inputs[4].value;
  const confirm=inputs[5].value;
  if(!nombre){showToast('Nombre requerido','error');return;}
  const editingId=modal.getAttribute('data-editing');
  const isEdit=editingId&&editingId!=='';
  if(!isEdit&&!password){showToast('Password requerido','error');return;}
  if(!isEdit&&password!==confirm){showToast('Passwords no coinciden','error');return;}
  const data={nombre:nombre,email:email,rol:rol};
  if(password)data.password=password;
  const promise=isEdit?apiPut('/api/usuarios/'+editingId,data):apiPost('/api/usuarios',data);
  promise.then(res=>{
    if(res.success){showToast(isEdit?'Usuario actualizado':'Usuario creado','success');closeModal('modalNuevoUsuario');modal.removeAttribute('data-editing');renderUsuarios();}
    else showToast(res.error||'Error al guardar','error');
  });
}
function eliminarUsuario(id,nombre){
  if(!confirm('Eliminar usuario "'+nombre+'"'))return;
  apiDelete('/api/usuarios/'+id).then(res=>{
    if(res.success){showToast('Usuario eliminado','success');renderUsuarios();}
    else showToast(res.error||'Error al eliminar','error');
  });
}

/* ==========================================
   AUDIT
   ========================================== */
let allAuditData = [];

function renderAudit(){
  apiGet(`/api/audit?emp_id=${HEADERS['X-Emp-Id']}`).then(res=>{
    if(!res.data)return;
    allAuditData = res.data;
    // Populate user filter
    const users = [...new Set(res.data.map(a => a.AUD_USUARIO || a.usuario).filter(Boolean))];
    const userSelect = document.getElementById('audit-user');
    if (userSelect && userSelect.options.length <= 1) {
      users.forEach(u => { const opt = document.createElement('option'); opt.value = u; opt.textContent = u; userSelect.appendChild(opt); });
    }
    filterAudit();
  }).catch(()=>{});
}

function filterAudit(){
  const tbody = document.getElementById('auditTableBody');
  if (!tbody) return;
  const search = (document.getElementById('audit-search')?.value || '').toLowerCase();
  const type = document.getElementById('audit-type')?.value || '';
  const user = document.getElementById('audit-user')?.value || '';
  const date = document.getElementById('audit-date')?.value || '';
  let filtered = allAuditData;
  if (search) filtered = filtered.filter(a => (a.AUD_ACCION||'').toLowerCase().includes(search) || (a.AUD_DETALLE||'').toLowerCase().includes(search) || (a.AUD_USUARIO||'').toLowerCase().includes(search));
  if (type) filtered = filtered.filter(a => (a.AUD_ACCION||'').toUpperCase() === type);
  if (user) filtered = filtered.filter(a => (a.AUD_USUARIO||'') === user);
  if (date) filtered = filtered.filter(a => a.AUD_FECHA && a.AUD_FECHA.startsWith(date));
  tbody.innerHTML = filtered.slice(0,50).map(a=>{
    const ts=a.AUD_FECHA||a.timestamp||'-';
    const usuario=a.AUD_USUARIO||a.usuario||'-';
    const accion=a.AUD_ACCION||a.accion||'-';
    const entidad=a.AUD_TABLA||a.AUD_ENTIDAD||a.entidad||'-';
    const detalle=a.AUD_DETALLE||a.detalle||'-';
    const ip=a.AUD_IP||'-';
    return '<tr>'+
      '<td style="font-size:12px;color:var(--text-muted);white-space:nowrap;">'+escHtml(ts)+'</td>'+
      '<td style="font-weight:500;">'+escHtml(usuario)+'</td>'+
      '<td>'+statusBadge(String(accion).toLowerCase())+'</td>'+
      '<td>'+escHtml(entidad)+'</td>'+
      '<td style="max-width:250px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;" title="'+escHtml(detalle)+'">'+escHtml(detalle)+'</td>'+
      '<td style="font-size:11px;color:var(--text-muted);">'+escHtml(ip)+'</td>'+
      '</tr>';
  }).join('');
}

function exportAudit(){
  if (!allAuditData.length) return;
  const header = 'Timestamp,Usuario,Accion,Entidad,Detalle,IP\n';
  const rows = allAuditData.map(a => `"${a.AUD_FECHA||''}","${a.AUD_USUARIO||''}","${a.AUD_ACCION||''}","${a.AUD_TABLA||''}","${(a.AUD_DETALLE||'').replace(/"/g,'""')}","${a.AUD_IP||''}"`).join('\n');
  const blob = new Blob([header + rows], { type: 'text/csv' });
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url; link.download = 'audit_log_' + new Date().toISOString().slice(0,10) + '.csv';
  link.click(); URL.revokeObjectURL(url);
}

/* ==========================================
   CHARTS
   ========================================== */
function initCharts(){
  if(pedidosChart)pedidosChart.destroy();
  if(revenueChart)revenueChart.destroy();
  const t=getTheme();
  const gridC=t==='dark'?'rgba(26,26,34,0.8)':'rgba(200,200,210,0.3)';
  const tickC=t==='dark'?'#4a4a5a':'#6b7280';

  const renderCharts=(labels,pedData,revData)=>{
    pedidosChart=new Chart(document.getElementById('chartPedidos'),{type:'line',data:{labels:labels,datasets:[{label:'Pedidos',data:pedData,borderColor:'#6366f1',backgroundColor:'rgba(99,102,241,0.05)',fill:true,tension:.4,pointRadius:3,pointBackgroundColor:'#6366f1',borderWidth:2}]},options:{responsive:true,plugins:{legend:{display:false}},scales:{x:{grid:{color:gridC},ticks:{color:tickC,font:{size:10}}},y:{beginAtZero:true,grid:{color:gridC},ticks:{color:tickC,font:{size:10},precision:0}}}}});
    revenueChart=new Chart(document.getElementById('chartRevenue'),{type:'bar',data:{labels:labels,datasets:[{label:'Ingresos',data:revData,backgroundColor:'rgba(245,158,11,0.15)',borderColor:'rgba(245,158,11,0.4)',borderWidth:1,borderRadius:4}]},options:{responsive:true,plugins:{legend:{display:false}},scales:{x:{grid:{display:false},ticks:{color:tickC,font:{size:10}}},y:{beginAtZero:true,grid:{color:gridC},ticks:{color:tickC,font:{size:10},callback:v=>v>=1000?'$'+(v/1000)+'k':'$'+v}}}}});
  };
  const diaCorto=iso=>{const d=new Date(iso+'T12:00:00');return isNaN(d)?iso:d.toLocaleDateString(undefined,{weekday:'short',day:'numeric'});};

  apiGet(`/api/dashboard/${HEADERS['X-Emp-Id']}/charts`).then(res=>{
    const d=(res&&res.success&&res.data)||{};
    const labels=(d.labels||[]).map(diaCorto);
    renderCharts(labels.length?labels:['-'],d.pedidos||[0],d.revenue||[0]);
    renderCancelaciones(d);
    renderActividad(d.actividad||[]);
  }).catch(()=>{renderCharts(['-'],[0],[0]);renderActividad([]);});
}

function renderCancelaciones(d){
  if(cancelChart)cancelChart.destroy();
  const t=getTheme();
  const gridC=t==='dark'?'rgba(26,26,34,0.8)':'rgba(200,200,210,0.3)';
  const tickC=t==='dark'?'#4a4a5a':'#6b7280';
  const meses=(d.cancelaciones_mes||[]);
  const nombres=meses.map(m=>{const x=new Date(m.mes+'-15T12:00:00');return isNaN(x)?m.mes:x.toLocaleDateString(undefined,{month:'short'});});
  const el=document.getElementById('chartCancelaciones');
  if(el)cancelChart=new Chart(el,{type:'bar',data:{labels:nombres,datasets:[{label:'Cancelaciones',data:meses.map(m=>m.total),backgroundColor:'rgba(239,68,68,0.15)',borderColor:'rgba(239,68,68,0.4)',borderWidth:1,borderRadius:4}]},options:{responsive:true,plugins:{legend:{display:false}},scales:{x:{grid:{display:false},ticks:{color:tickC,font:{size:10}}},y:{beginAtZero:true,grid:{color:gridC},ticks:{color:tickC,font:{size:10},precision:0}}}}});
  const r=d.cancelaciones_resumen||{};
  const c=document.getElementById('pol-cancelados-mes');if(c)c.textContent=r.mes||0;
  const p=document.getElementById('pol-penalizaciones');if(p)p.textContent=formatCurrency(r.penalizaciones||0);
}
function initCancelChart(){/* se dibuja con datos reales en initCharts -> renderCancelaciones */}

/* MRR/Usage charts removed - canvas IDs don't exist in HTML */

/* ==========================================
   MAPS
   ========================================== */
function initDashboardMap(){
  if(dashboardMap)return;
  try{
    dashboardMap=L.map('dashboardMap',{zoomControl:false}).setView([19.4326,-99.1332],12);
    const t=getTheme();
    L.tileLayer(t==='dark'?'https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png':'https://{s}.basemaps.cartocdn.com/rastertiles/voyager/{z}/{x}/{y}{r}.png',{attribution:''}).addTo(dashboardMap);
  }catch(e){}
}

function initDashboardMapFromChofres(){
  apiGet(`/api/tracking/live?emp_id=${HEADERS['X-Emp-Id']}`).then(res=>{
    if(!dashboardMap)return;
    const pts=(res.data||[]).filter(d=>d.TRK_LATITUD!=null&&d.TRK_LONGITUD!=null);
    if(!pts.length){
      // Estado vacio honesto: sin choferes reportando GPS no se inventan posiciones.
      const box=document.getElementById('dashboardMap');
      if(box&&!box.querySelector('.map-empty')){const m=document.createElement('div');m.className='map-empty';m.style.cssText='position:absolute;inset:auto 0 8px 0;text-align:center;font-size:11px;color:var(--text-muted);z-index:500;pointer-events:none;';m.textContent='Ningun chofer esta reportando GPS en este momento';box.appendChild(m);}
      return;
    }
    pts.forEach(d=>{
      const lat=Number(d.TRK_LATITUD),lng=Number(d.TRK_LONGITUD);
      const nombre=(d.CHO_NOMBRE||'')+' '+(d.CHO_APELLIDO||'');
      L.circleMarker([lat,lng],{radius:6,color:'#10b981',fillColor:'#10b981',fillOpacity:0.9,weight:2})
        .addTo(dashboardMap)
        .bindPopup('<b>'+escHtml(nombre)+'</b><br>GPS: '+lat.toFixed(4)+', '+lng.toFixed(4)+'<br>Vel: '+Number(d.TRK_VELOCIDAD||0)+' km/h');
    });
    if(pts.length>1)dashboardMap.fitBounds(L.latLngBounds(pts.map(d=>[Number(d.TRK_LATITUD),Number(d.TRK_LONGITUD)])).pad(0.2));
    else dashboardMap.setView([Number(pts[0].TRK_LATITUD),Number(pts[0].TRK_LONGITUD)],13);
  }).catch(()=>{});
}

const ESTADO_TXT={PENDIENTE:'creado',ASIGNADO:'asignado',EN_RUTA:'en ruta',RECOGIDO:'recogido',ENTREGADO:'entregado',NO_ENTREGADO:'no entregado',CANCELADO:'cancelado',ELIMINADO:'eliminado',FALLIDO:'fallido'};
function renderActividad(items){
  const el=document.getElementById('activityFeed');
  if(!el)return;
  if(!items.length){el.innerHTML='<div style="text-align:center;padding:24px;color:var(--text-muted);font-size:12px;">Aun no hay actividad registrada</div>';return;}
  const dot={ENTREGADO:'green',EN_RUTA:'yellow',CANCELADO:'red',NO_ENTREGADO:'red',FALLIDO:'red'};
  el.innerHTML=items.map(a=>{
    const est=String(a.estado||'').toUpperCase();
    const txt='Pedido '+(a.pedido||'')+' '+(ESTADO_TXT[est]||est.toLowerCase())+(a.usuario&&a.usuario!=='SYSTEM'?' por '+a.usuario:'');
    const f=parseFecha(a.fecha);
    return '<div style="display:flex;gap:12px;padding:10px 0;border-bottom:1px solid var(--border-primary);"><div class="activity-dot '+(dot[est]||'')+'"></div><div style="flex:1;"><div style="font-size:12px;font-weight:400;">'+escHtml(txt)+'</div><div style="font-size:10px;color:var(--text-muted);margin-top:2px;">'+escHtml(f?f.toLocaleString():'')+'</div></div></div>';
  }).join('');
}
function initActivityFeed(){/* se llena con datos reales en initCharts -> renderActividad */}

/* ==========================================
   ZONAS Y RUTAS
   ========================================== */
let currentServicio='EXPRESS';

function switchServicioTab(serv){
  currentServicio=serv;
  document.querySelectorAll('.servicio-tab').forEach(t=>{
    const isActive=t.getAttribute('data-servicio')===serv;
    t.style.background=isActive?'var(--accent)':'var(--bg-tertiary)';
    t.style.color=isActive?'#fff':'var(--text-secondary)';
    t.style.borderColor=isActive?'var(--accent)':'var(--border-primary)';
    t.classList.toggle('active',isActive);
  });
  document.querySelectorAll('.servicio-panel').forEach(p=>p.style.display='none');
  const panel=document.getElementById('panel-'+serv);
  if(panel)panel.style.display='block';
  calcularEjemploTarifa(serv);
}

function calcularEjemploTarifa(serv){
  const inputs=document.querySelectorAll('.tarifa-input[data-serv="'+serv+'"]');
  const vals={};
  inputs.forEach(inp=>{vals[inp.getAttribute('data-field')]=parseFloat(inp.value)||0;});
  const peso=5,km=10;
  const costo=vals.monto_base+(peso*vals.monto_por_kg)+(km*vals.monto_por_km);
  const total=Math.max(costo,vals.monto_minimo);
  const el=document.getElementById('ejemplo-'+serv);
  if(el)el.textContent='$'+total.toFixed(2);
}

function calcularEjemplo(){
  const peso=parseFloat(document.getElementById('test-peso').value)||1;
  const largo=parseFloat(document.getElementById('test-largo').value)||0;
  const ancho=parseFloat(document.getElementById('test-ancho').value)||0;
  const alto=parseFloat(document.getElementById('test-alto').value)||0;
  const dist=parseFloat(document.getElementById('test-distancia').value)||0;
  const valor=parseFloat(document.getElementById('test-valor').value)||0;
  const inputs=document.querySelectorAll('.tarifa-input[data-serv="'+currentServicio+'"]');
  const vals={};
  inputs.forEach(inp=>{vals[inp.getAttribute('data-field')]=parseFloat(inp.value)||0;});
  const pesoVol=(largo*ancho*alto)/5000;
  const pesoCobrar=Math.max(peso,pesoVol);
  const costoBase=vals.monto_base;
  const costoKg=pesoCobrar*vals.monto_por_kg;
  const costoKm=dist*vals.monto_por_km;
  const m3=(largo*ancho*alto)/1000000;
  const costoVol=(pesoVol>peso)?m3*(vals.monto_por_m3||0):0;
  const subtotal=costoBase+costoKg+costoKm+costoVol;
  const seguro=valor*(vals.seguro_pct||0)/100;
  const total=Math.max(subtotal+seguro,vals.monto_minimo);
  document.getElementById('res-peso-real').textContent=peso+' kg';
  document.getElementById('res-peso-vol').textContent=pesoVol.toFixed(2)+' kg';
  document.getElementById('res-base').textContent='$'+costoBase.toFixed(2);
  document.getElementById('res-peso').textContent='$'+costoKg.toFixed(2);
  document.getElementById('res-km').textContent='$'+costoKm.toFixed(2);
  document.getElementById('res-vol').textContent='$'+costoVol.toFixed(2);
  document.getElementById('res-seguro').textContent='$'+seguro.toFixed(2);
  document.getElementById('res-total').textContent='$'+total.toFixed(2);
  document.getElementById('cotizador-resultado').style.display='block';
}

function guardarNuevaZona(){
  const nombre=document.getElementById('zon-nombre').value.trim();
  if(!nombre){showToast('El nombre de la zona es requerido','error');return;}
  const tarifas=['EXPRESS','ESTANDAR','ECONOMICO'].map(serv=>{
    const inputs=document.querySelectorAll('.tarifa-input[data-serv="'+serv+'"]');
    const vals={};
    inputs.forEach(inp=>{vals[inp.getAttribute('data-field')]=parseFloat(inp.value)||0;});
    vals.servicio=serv;return vals;
  });
  const payload={
    nombre:nombre,descripcion:document.getElementById('zon-descripcion').value.trim(),
    color:document.getElementById('zon-color').value,
    radio_km:parseFloat(document.getElementById('zon-radio').value)||5,
    centro_lat:parseFloat(document.getElementById('zon-lat').value)||19.4326,
    centro_lng:parseFloat(document.getElementById('zon-lng').value)||-99.1332,
    tarifas:tarifas
  };
  const editingId=document.getElementById('modalNuevaZona').getAttribute('data-editing');
  const isEdit=editingId&&editingId!=='';
  const url=isEdit?'/api/zonas/'+editingId:'/api/zonas';
  const method=isEdit?apiPut:apiPost;
  method(url,payload).then(res=>{
    if(res.success){
      showToast(isEdit?'Zona actualizada':'Zona "'+nombre+'" creada con 3 tarifas','success');
      closeModal('modalNuevaZona');resetModalZona();loadZonas();
    }else showToast(res.error||'Error al guardar zona','error');
  }).catch(()=>showToast('Error de conexion','error'));
}

function loadZonas(){
  apiGet(`/api/zonas?emp_id=${HEADERS['X-Emp-Id']}`).then(res=>{
    if(res.success){DB_ZONAS=res.data;renderZonasMap();renderZonasList();}
  }).catch(()=>{
    DB_ZONAS=[];renderZonasMap();renderZonasList();
  });
}

function renderZonasMap(){
  if(!rutasMap){
    try{
      rutasMap=L.map('rutasMap').setView([19.4326,-99.1332],12);
      const tileUrl=getTheme()==='dark'?'https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png':'https://{s}.basemaps.cartocdn.com/rastertiles/voyager/{z}/{x}/{y}{r}.png';
      L.tileLayer(tileUrl,{attribution:''}).addTo(rutasMap);
    }catch(e){return;}
  }
  rutasMap.invalidateSize();
  DB_ZONAS.forEach(z=>{
    const lat=parseFloat(z.ZON_CENTRO_LAT)||19.43;
    const lng=parseFloat(z.ZON_CENTRO_LNG)||-99.13;
    const radio=parseFloat(z.ZON_RADIO_KM)||5;
    const color=safeColor(z.ZON_COLOR);
    const tarifaBase=(z.tarifas&&z.tarifas.length>0)?z.tarifas.find(t=>t.ZTA_SERVICIO==='ESTANDAR')||z.tarifas[0]:null;
    const precio=tarifaBase?'$'+parseFloat(tarifaBase.ZTA_MONTO_BASE||0).toFixed(0):'-';
    L.circle([lat,lng],{radius:radio*1000,color:color,fillColor:color,fillOpacity:0.1,weight:2}).addTo(rutasMap).bindPopup('<b>'+escHtml(z.ZON_NOMBRE)+'</b><br>Radio: '+radio+'km<br>Tarifa base: '+precio);
  });
}

function renderZonasList(){
  const container=document.getElementById('zonasList');
  if(!container)return;
  if(DB_ZONAS.length===0){container.innerHTML='<div style="text-align:center;padding:20px;color:var(--text-muted);font-size:12px;">No hay zonas configuradas</div>';return;}
  container.innerHTML=DB_ZONAS.map(z=>{
    const tarifa=(z.tarifas&&z.tarifas.length>0)?z.tarifas.find(t=>t.ZTA_SERVICIO==='ESTANDAR')||z.tarifas[0]:null;
    const precio=tarifa?'$'+parseFloat(tarifa.ZTA_MONTO_BASE||0).toFixed(0):'-';
    const servicios=(z.tarifas||[]).map(t=>'<span style="font-size:9px;padding:2px 6px;border-radius:4px;background:var(--bg-tertiary);border:1px solid var(--border-primary);color:var(--text-muted);">'+escHtml(t.ZTA_SERVICIO)+' $'+parseFloat(t.ZTA_MONTO_BASE||0).toFixed(0)+'</span>').join(' ');
    return '<div style="display:flex;justify-content:space-between;align-items:center;padding:12px 0;border-bottom:1px solid var(--border-primary);">'+
      '<div style="display:flex;align-items:center;gap:10px;flex:1;min-width:0;">'+
        '<div style="width:10px;height:10px;border-radius:50%;background:'+safeColor(z.ZON_COLOR)+';flex-shrink:0;"></div>'+
        '<div style="min-width:0;">'+
          '<div style="font-size:12px;font-weight:500;">'+escHtml(z.ZON_NOMBRE)+'</div>'+
          '<div style="font-size:10px;color:var(--text-muted);">Radio: '+escHtml(z.ZON_RADIO_KM)+'km</div>'+
          '<div style="margin-top:4px;display:flex;gap:4px;flex-wrap:wrap;">'+servicios+'</div>'+
        '</div>'+
      '</div>'+
      '<div style="text-align:right;display:flex;align-items:center;gap:12px;">'+
        '<div><div style="font-size:14px;font-weight:600;color:var(--text-primary);">'+precio+'</div><div style="font-size:9px;color:var(--text-muted);">base envio</div></div>'+
        '<div style="display:flex;gap:4px;">'+
          '<button class="btn btn-ghost btn-sm" onclick="editarZona('+Number(z.ZON_ID)+')" title="Editar" style="padding:4px 8px;"><i class="fas fa-pen" style="font-size:10px;"></i></button>'+
          '<button class="btn btn-ghost btn-sm" onclick="eliminarZona('+Number(z.ZON_ID)+','+jsArg(z.ZON_NOMBRE)+')" title="Eliminar" style="padding:4px 8px;color:var(--danger,#ef4444);"><i class="fas fa-trash" style="font-size:10px;"></i></button>'+
        '</div>'+
      '</div></div>';
  }).join('');
}

function editarZona(zonId){
  const zona=DB_ZONAS.find(z=>z.ZON_ID==zonId);
  if(!zona){showToast('Zona no encontrada','error');return;}
  document.getElementById('zon-nombre').value=zona.ZON_NOMBRE||'';
  document.getElementById('zon-descripcion').value=zona.ZON_DESCRIPCION||'';
  document.getElementById('zon-color').value=zona.ZON_COLOR||'#6366f1';
  document.getElementById('zon-color-hex').textContent=zona.ZON_COLOR||'#6366f1';
  ['EXPRESS','ESTANDAR','ECONOMICO'].forEach(serv=>{
    const t=(zona.tarifas||[]).find(x=>x.ZTA_SERVICIO===serv);
    document.querySelectorAll('.tarifa-input[data-serv="'+serv+'"]').forEach(inp=>{
      const field=inp.getAttribute('data-field');
      if(t&&t[field]!==undefined&&t[field]!==null)inp.value=t[field];
    });
    calcularEjemploTarifa(serv);
  });
  document.getElementById('modalNuevaZona').setAttribute('data-editing',zonId);
  const hdr=document.querySelector('#modalNuevaZona .modal-header h3');
  if(hdr)hdr.innerHTML='<i class="fas fa-edit" style="margin-right:8px;color:var(--accent);"></i> Editar Zona: '+escHtml(zona.ZON_NOMBRE);
  const btn=document.querySelector('#modalNuevaZona .modal-footer .btn-primary');
  if(btn)btn.innerHTML='<i class="fas fa-save" style="font-size:10px;"></i> Actualizar Zona';
  switchServicioTab('EXPRESS');
  openModal('modalNuevaZona');
  setTimeout(()=>{
    initZonaPickerMap();
    const lat=parseFloat(zona.ZON_CENTRO_LAT)||19.4326;
    const lng=parseFloat(zona.ZON_CENTRO_LNG)||-99.1332;
    const radio=parseFloat(zona.ZON_RADIO_KM)||5;
    zonaPickerMap.setView([lat,lng],15);
    zonaPickerMarker.setLatLng([lat,lng]);
    actualizarCirculoZona(lat,lng,radio);
    actualizarUbicacionZona(lat,lng);
  },300);
}

function eliminarZona(zonId,nombre){
  if(!confirm('Eliminar la zona "'+nombre+'"?\n\nSe eliminaran todas sus tarifas.'))return;
  apiDelete('/api/zonas/'+zonId).then(res=>{
    if(res.success){showToast('Zona "'+nombre+'" eliminada','success');loadZonas();}
    else showToast(res.error||'Error al eliminar','error');
  }).catch(()=>showToast('Error de conexion','error'));
}

function resetModalZona(){
  document.getElementById('modalNuevaZona').removeAttribute('data-editing');
  const hdr=document.querySelector('#modalNuevaZona .modal-header h3');
  if(hdr)hdr.innerHTML='<i class="fas fa-map-marked-alt" style="margin-right:8px;color:var(--accent);"></i> Nueva Zona de Cobertura';
  const btn=document.querySelector('#modalNuevaZona .modal-footer .btn-primary');
  if(btn)btn.innerHTML='<i class="fas fa-save" style="font-size:10px;"></i> Guardar Zona';
  document.getElementById('zon-nombre').value='';
  document.getElementById('zon-descripcion').value='';
  document.getElementById('zon-color').value='#6366f1';
  document.getElementById('zon-color-hex').textContent='#6366f1';
  document.getElementById('zon-direccion').value='';
  document.getElementById('zon-direccion-resultado').style.display='none';
  document.getElementById('zon-lat').value=19.4326;
  document.getElementById('zon-lng').value=-99.1332;
  document.getElementById('zon-radio').value=5;
  ['EXPRESS','ESTANDAR','ECONOMICO'].forEach(serv=>calcularEjemploTarifa(serv));
  switchServicioTab('EXPRESS');
  setTimeout(()=>{
    initZonaPickerMap();
    if(zonaPickerMap&&zonaPickerMarker){
      zonaPickerMap.setView([19.4326,-99.1332],12);
      zonaPickerMarker.setLatLng([19.4326,-99.1332]);
      actualizarCirculoZona(19.4326,-99.1332,5);
    }
  },200);
}

function initRutasMap(){loadZonas();}

/* ==========================================
   MAPA PICKER (Buscador de direccion)
   ========================================== */
let zonaPickerMap=null,zonaPickerMarker=null,zonaPickerCircle=null;

function initZonaPickerMap(){
  if(zonaPickerMap){zonaPickerMap.invalidateSize();return;}
  try{
    const isDark=getTheme()==='dark';
    const tileUrl=isDark?'https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png':'https://{s}.basemaps.cartocdn.com/rastertiles/voyager/{z}/{x}/{y}{r}.png';
    zonaPickerMap=L.map('zon-map-picker',{zoomControl:false}).setView([19.4326,-99.1332],12);
    L.tileLayer(tileUrl,{attribution:''}).addTo(zonaPickerMap);
    L.control.zoom({position:'topright'}).addTo(zonaPickerMap);
    zonaPickerMarker=L.marker([19.4326,-99.1332],{draggable:true}).addTo(zonaPickerMap);
    const radio=parseFloat(document.getElementById('zon-radio').value)||5;
    zonaPickerCircle=L.circle([19.4326,-99.1332],{radius:radio*1000,color:'#6366f1',fillColor:'#6366f1',fillOpacity:0.08,weight:2,dashArray:'5,5'}).addTo(zonaPickerMap);
    zonaPickerMarker.on('dragend',e=>{const pos=e.target.getLatLng();actualizarUbicacionZona(pos.lat,pos.lng);});
    zonaPickerMap.on('click',e=>{zonaPickerMarker.setLatLng(e.latlng);actualizarUbicacionZona(e.latlng.lat,e.latlng.lng);});
    document.getElementById('zon-radio').addEventListener('input',function(){if(zonaPickerMarker){const pos=zonaPickerMarker.getLatLng();actualizarCirculoZona(pos.lat,pos.lng,parseFloat(this.value)||5);}});
  }catch(e){console.warn('Map picker error:',e);}
}

function actualizarUbicacionZona(lat,lng){
  document.getElementById('zon-lat').value=lat.toFixed(6);
  document.getElementById('zon-lng').value=lng.toFixed(6);
  const radio=parseFloat(document.getElementById('zon-radio').value)||5;
  actualizarCirculoZona(lat,lng,radio);
  const color=document.getElementById('zon-color').value||'#6366f1';
  if(zonaPickerMarker){
    zonaPickerMarker.setIcon(L.divIcon({className:'',html:'<div style="width:24px;height:24px;background:'+color+';border:3px solid #fff;border-radius:50%;box-shadow:0 2px 6px rgba(0,0,0,0.4);"></div>',iconSize:[24,24],iconAnchor:[12,12]}));
  }
  reverseGeocode(lat,lng);
}

function actualizarCirculoZona(lat,lng,radio){if(zonaPickerCircle){zonaPickerCircle.setLatLng([lat,lng]);zonaPickerCircle.setRadius(radio*1000);}}

function reverseGeocode(lat,lng){
  const el=document.getElementById('zon-direccion-resultado');
  fetch('https://nominatim.openstreetmap.org/reverse?format=json&lat='+lat+'&lon='+lng+'&addressdetails=1&accept-language=es',{headers:{'User-Agent':'LastMilePlatform/1.0'}})
  .then(r=>r.json()).then(data=>{if(data.display_name){el.textContent=data.display_name;el.style.display='block';el.style.color='var(--accent)';}}).catch(()=>{});
}

function buscarDireccion(){
  const query=document.getElementById('zon-direccion').value.trim();
  if(!query){showToast('Escribe una direccion para buscar','error');return;}
  fetch('https://nominatim.openstreetmap.org/search?format=json&q='+encodeURIComponent(query)+'&limit=1&accept-language=es',{headers:{'User-Agent':'LastMilePlatform/1.0'}})
  .then(r=>r.json()).then(results=>{
    if(results.length===0){showToast('Direccion no encontrada. Intenta con mas detalle.','error');return;}
    const r=results[0];const lat=parseFloat(r.lat);const lng=parseFloat(r.lon);
    zonaPickerMap.setView([lat,lng],15);zonaPickerMarker.setLatLng([lat,lng]);
    actualizarUbicacionZona(lat,lng);
    document.getElementById('zon-direccion-resultado').textContent=r.display_name;
    document.getElementById('zon-direccion-resultado').style.display='block';
    showToast('Direccion encontrada','success');
  }).catch(()=>showToast('Error al buscar direccion','error'));
}

/* ==========================================
   REFRESH ALL
   ========================================== */
function refreshData(){
  showToast('Actualizando datos...','info');
  setTimeout(()=>{
    loadDashboard();renderPedidos();renderChoferes();renderVehiculos();
    renderClientes();renderCFDI();renderPagos();loadBilling();renderUsuarios();renderAudit();
    renderReferidos();loadNotifications();
    showToast('Datos actualizados','success');
  },800);
}

/* ==========================================
   REFERIDOS
   ========================================== */
async function renderReferidos(){
  try{
    const res=await fetch(API_BASE+'/api/referrals/stats',{headers:HEADERS});
    const data=await res.json();
    if(!data.success) return;
    document.getElementById('refMyCode').value=data.referral_code||'';
    document.getElementById('refMyLink').value=window.location.origin+'/register?ref='+(data.referral_code||'');
    document.getElementById('refTotalReferrals').textContent=data.total_referrals||0;
    document.getElementById('refActiveReferrals').textContent=data.active_referrals||0;
    const tbody=document.getElementById('refTableBody');
    if(!data.referrals||data.referrals.length===0){
      tbody.innerHTML='<tr><td colspan="4" style="text-align:center;padding:24px;color:var(--text-muted);font-size:13px;">Aún no tienes referidos. ¡Comparte tu código!</td></tr>';
      return;
    }
    tbody.innerHTML=data.referrals.map(r=>`<tr style="border-bottom:1px solid var(--border-primary);">
      <td style="padding:10px 12px;font-size:13px;">${escHtml(r.REFREFERRED_NAME||'N/A')}</td>
      <td style="padding:10px 12px;font-size:12px;color:var(--text-muted);">${escHtml(r.REFREFERRED_EMAIL||'N/A')}</td>
      <td style="padding:10px 12px;font-size:12px;color:var(--text-muted);">${new Date(r.REF_FECHA).toLocaleDateString('es-MX')}</td>
      <td style="padding:10px 12px;"><span style="padding:3px 10px;border-radius:12px;font-size:11px;font-weight:500;background:${r.REF_STATUS==='ACTIVE'?'var(--success-bg)':'var(--danger-bg)'};color:${r.REF_STATUS==='ACTIVE'?'var(--success)':'var(--danger)'};">${r.REF_STATUS==='ACTIVE'?'Activo':'Inactivo'}</span></td>
    </tr>`).join('');
  }catch(e){console.error('Error loading referrals:',e);}
}
function copyRefCode(){navigator.clipboard.writeText(document.getElementById('refMyCode').value).then(()=>showToast('Código copiado','success'));}
function copyRefLink(){navigator.clipboard.writeText(document.getElementById('refMyLink').value).then(()=>showToast('Link copiado','success'));}

/* ==========================================
   INIT
   ========================================== */
window.addEventListener('load',()=>{
  loadDashboard();renderPedidos();renderChoferes();renderVehiculos();
  renderClientes();renderCFDI();renderPagos();loadBilling();renderUsuarios();renderAudit();
  renderReferidos();
  initCharts();initCancelChart();initActivityFeed();loadNotifications();
  setTimeout(()=>{initDashboardMap();initDashboardMapFromChofres();},500);
});

/* Theme toggle */
function toggleTheme(){ThemeManager.toggle();const icon=document.getElementById('theme-icon');if(icon)icon.className=getTheme()==='dark'?'fas fa-sun':'fas fa-moon'}

/* Re-render charts + maps on theme change */
window.addEventListener('themechange',()=>{
  const t=getTheme();
  const gridC=t==='dark'?'rgba(26,26,34,0.8)':'rgba(200,200,210,0.3)';
  const tickC=t==='dark'?'#4a4a5a':'#6b7280';
  if(pedidosChart){pedidosChart.options.scales.x.grid.color=gridC;pedidosChart.options.scales.y.grid.color=gridC;pedidosChart.options.scales.x.ticks.color=tickC;pedidosChart.options.scales.y.ticks.color=tickC;pedidosChart.update()}
  if(revenueChart){revenueChart.options.scales.x.grid.color=gridC;revenueChart.options.scales.y.grid.color=gridC;revenueChart.options.scales.x.ticks.color=tickC;revenueChart.options.scales.y.ticks.color=tickC;revenueChart.update()}
  if(dashboardMap){dashboardMap.eachLayer(l=>{if(l._url)l.setUrl(t==='dark'?'https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png':'https://{s}.basemaps.cartocdn.com/rastertiles/voyager/{z}/{x}/{y}{r}.png')})}
  if(rutasMap){rutasMap.eachLayer(l=>{if(l._url)l.setUrl(t==='dark'?'https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png':'https://{s}.basemaps.cartocdn.com/rastertiles/voyager/{z}/{x}/{y}{r}.png')})}
});

/* Color picker + tarifa input listeners */
document.addEventListener('DOMContentLoaded',()=>{
  const colorInput=document.getElementById('zon-color');
  if(colorInput){
    colorInput.addEventListener('input',()=>{
      const hex=document.getElementById('zon-color-hex');
      if(hex)hex.textContent=colorInput.value;
      const color=colorInput.value;
      if(zonaPickerMarker&&zonaPickerMap){
        zonaPickerMarker.setIcon(L.divIcon({className:'',html:'<div style="width:24px;height:24px;background:'+color+';border:3px solid #fff;border-radius:50%;box-shadow:0 2px 6px rgba(0,0,0,0.4);"></div>',iconSize:[24,24],iconAnchor:[12,12]}));
      }
      if(zonaPickerCircle)zonaPickerCircle.setStyle({color:color,fillColor:color});
    });
  }
  document.querySelectorAll('.tarifa-input').forEach(inp=>{
    inp.addEventListener('input',()=>{calcularEjemploTarifa(inp.getAttribute('data-serv'));});
  });
  const dirInput=document.getElementById('zon-direccion');
  if(dirInput){dirInput.addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();buscarDireccion();}});}
  // Close modal on overlay click
  document.querySelectorAll('.modal-overlay').forEach(overlay=>{
    overlay.addEventListener('click',e=>{
      if(e.target===overlay){
        overlay.classList.remove('show');
        if(overlay.id==='modalNuevaZona')resetModalZona();
      }
  });
});
});

/* ==========================================
   NOTIFICATIONS
   ========================================== */
function toggleNotifDropdown(){
  const dd=document.getElementById('notif-dropdown');
  if(dd.style.display==='none'){dd.style.display='block';loadNotifications();}
  else dd.style.display='none';
}
document.addEventListener('click',e=>{
  const bell=document.getElementById('notif-bell');
  const dd=document.getElementById('notif-dropdown');
  if(bell&&dd&&!bell.contains(e.target))dd.style.display='none';
});

async function loadNotifications(){
  const list=document.getElementById('notif-list');
  const empty=document.getElementById('notif-empty');
  if(!list)return;
  list.innerHTML='<div style="padding:16px;text-align:center;font-size:12px;color:var(--text-muted);">Cargando...</div>';
  empty.style.display='none';
  const notifs=[];
  try{
    const [statsRes,pagosRes,chofRes]=await Promise.all([
      apiFetch('/api/pedidos/estadisticas'),
      apiFetch('/api/pagos/resumen'),
      apiFetch('/api/choferes')
    ]);
    if(statsRes&&statsRes.data){
      const d=statsRes.data;
      if(d.pendientes>0)notifs.push({icon:'fa-box',color:'var(--warning)',text:d.pendientes+' pedidos pendientes',section:'pedidos'});
      if(d.cancelados>0)notifs.push({icon:'fa-times-circle',color:'var(--danger)',text:d.cancelados+' pedidos cancelados',section:'pedidos'});
    }
    if(pagosRes&&pagosRes.data){
      const pend=pagosRes.data.filter(p=>(p.TRP_ESTATUS||p.PAG_ESTADO||'').toUpperCase()==='PENDIENTE');
      if(pend.length>0)notifs.push({icon:'fa-dollar-sign',color:'var(--warning)',text:pend.length+' pagos pendientes de cobro',section:'pagos'});
    }
    if(chofRes&&chofRes.data){
      const inact=chofRes.data.filter(c=>(c.CHO_ESTATUS||'').toUpperCase()==='INACTIVO');
      if(inact.length>0)notifs.push({icon:'fa-user-xmark',color:'var(--danger)',text:inact.length+' choferes inactivos',section:'choferes'});
    }
  }catch(e){console.warn('notif error',e);}

  const countEl=document.getElementById('notif-count');
  if(notifs.length>0){
    countEl.style.display='flex';
    countEl.textContent=notifs.length;
    list.innerHTML=notifs.map(n=>'<div class="notif-item" onclick="event.stopPropagation();document.getElementById(\'notif-dropdown\').style.display=\'none\';document.querySelector(\'[data-section='+n.section+']\').click();" style="padding:10px 16px;display:flex;align-items:center;gap:10px;cursor:pointer;border-bottom:1px solid var(--border-primary);transition:background 0.15s;font-size:12px;"><i class="fas '+n.icon+'" style="color:'+n.color+';font-size:13px;width:18px;text-align:center;"></i><span>'+n.text+'</span></div>').join('');
    list.querySelectorAll('.notif-item').forEach(el=>el.addEventListener('mouseenter',()=>el.style.background='var(--bg-card-hover)'));
    list.querySelectorAll('.notif-item').forEach(el=>el.addEventListener('mouseleave',()=>el.style.background=''));
    empty.style.display='none';
  }else{
    countEl.style.display='none';
    list.innerHTML='';
    empty.style.display='block';
  }
}

async function apiFetch(endpoint){
  try{
    const resp=await fetch(API_BASE+endpoint,{headers:HEADERS});
    if(!resp.ok)return null;
    return await resp.json();
  }catch(e){return null;}
}

function refreshNotifications(){loadNotifications();}

/* ============================================
   MULTI-COUNTRY ANALYTICS
   ============================================ */
async function loadMultiCountryAnalytics(){
  try{
    const r=await apiGet('/api/analytics/multi-country');
    if(!r||!r.success)return;
    const d=r.data;
    document.getElementById('mc-tenants').textContent=d.total_tenants||0;
    document.getElementById('mc-countries').textContent=(d.countries_supported||[]).length;
    const totalDocs=(d.fiscal_documents||[]).reduce((s,x)=>s+x.count,0);
    document.getElementById('mc-docs').textContent=totalDocs;
    const totalMethods=(d.payment_methods||[]).reduce((s,x)=>s+x.methods,0);
    document.getElementById('mc-methods').textContent=totalMethods;
    const fiscalGrid=document.getElementById('mc-fiscal-grid');
    if(fiscalGrid&&(d.fiscal_configured||[]).length){
      const flags={MX:'🇲🇽',BR:'🇧🇷',CO:'🇨🇴',AR:'🇦🇷',CL:'🇨🇱',PE:'🇵🇪',UY:'🇺🇾',EC:'🇪🇨'};
      fiscalGrid.innerHTML=d.fiscal_configured.map(x=>`<div style="padding:6px 12px;border-radius:8px;background:var(--accent-bg);font-size:12px;"><strong>${flags[x.country]||''} ${escHtml(x.country)}</strong> <span style="color:var(--text-muted);">${Number(x.tenants)||0} tenant(s)</span></div>`).join('');
    }else if(fiscalGrid){
      fiscalGrid.innerHTML='<span style="font-size:12px;color:var(--text-muted);">Aun no hay configuracion fiscal</span>';
    }
    const payGrid=document.getElementById('mc-payment-grid');
    if(payGrid&&(d.payment_methods||[]).length){
      const flags={MX:'🇲🇽',BR:'🇧🇷',CO:'🇨🇴',AR:'🇦🇷',CL:'🇨🇱',PE:'🇵🇪',UY:'🇺🇾',EC:'🇪🇨'};
      payGrid.innerHTML=d.payment_methods.map(x=>`<div style="padding:6px 12px;border-radius:8px;background:var(--success-bg);font-size:12px;"><strong>${flags[x.country]||''} ${escHtml(x.country)}</strong> <span style="color:var(--text-muted);">${Number(x.methods)||0} metodo(s)</span></div>`).join('');
    }else if(payGrid){
      payGrid.innerHTML='<span style="font-size:12px;color:var(--text-muted);">Sin metodos de pago configurados</span>';
    }
  }catch(e){console.error('Multi-country analytics:',e);}
}
document.addEventListener('DOMContentLoaded',()=>{loadMultiCountryAnalytics();});

/* ==========================================
   WEBSOCKET GPS - Admin real-time tracking
   ========================================== */
let adminWs = null;
let adminWsMarkers = {};

function connectAdminWS() {
  try {
    const API_BASE = window.location.origin;
    adminWs = io(API_BASE, { transports: ['websocket', 'polling'], reconnection: true, auth: { token: LMAuth.getToken() || '' } });
    adminWs.on('connect', () => {
      adminWs.emit('subscribe', { emp_id: Number(HEADERS['X-Emp-Id']) || 1 });
      console.log('[WS-ADMIN] Connected');
    });
    adminWs.on('driver_location', (data) => {
      if (!dashboardMap) return;
      const id = 'admin_driver_' + data.choId;
      if (adminWsMarkers[id]) {
        adminWsMarkers[id].setLatLng([data.lat, data.lng]);
        adminWsMarkers[id].setPopupContent(
          '<b>' + escHtml(data.nombre) + ' ' + escHtml(data.apellido || '') + '</b><br>' +
          'GPS: ' + data.lat.toFixed(4) + ', ' + data.lng.toFixed(4) + '<br>' +
          'Vel: ' + data.speed + ' km/h<br>Bat: ' + data.battery + '%'
        );
      } else {
        const marker = L.circleMarker([data.lat, data.lng], {
          radius: 6, color: '#10b981', fillColor: '#10b981', fillOpacity: 0.9, weight: 2
        }).addTo(dashboardMap);
        marker.bindPopup('<b>'+escHtml(data.nombre||'')+' '+escHtml(data.apellido||'')+'</b>');
        adminWsMarkers[id] = marker;
      }
    });
    adminWs.on('disconnect', () => { console.log('[WS-ADMIN] Disconnected'); });
  } catch (e) { console.warn('[WS-ADMIN] Error:', e); }
}

setTimeout(() => { connectAdminWS(); }, 1000);

/* ==========================================
   SUPPORT TICKETS
   ========================================== */
async function loadTickets() {
  try {
    const r = await fetch(API_BASE + '/api/tickets', { headers: HEADERS });
    const data = await r.json();
    if (!data.success) return;
    const tbody = document.getElementById('ticketsTableBody');
    const tickets = data.tickets || [];

    // Update KPIs
    const abiertos = tickets.filter(t => t.TICKET_ESTADO === 'ABIERTO').length;
    const proceso = tickets.filter(t => t.TICKET_ESTADO === 'EN_PROCESO').length;
    const resueltos = tickets.filter(t => t.TICKET_ESTADO === 'RESUELTO' || t.TICKET_ESTADO === 'CERRADO').length;
    const kpiAbiertos = document.getElementById('tickets-abiertos');
    const kpiProceso = document.getElementById('tickets-proceso');
    const kpiResueltos = document.getElementById('tickets-resueltos');
    if (kpiAbiertos) kpiAbiertos.textContent = abiertos;
    if (kpiProceso) kpiProceso.textContent = proceso;
    if (kpiResueltos) kpiResueltos.textContent = resueltos;

    if (!tbody) return;
    if (tickets.length === 0) {
      tbody.innerHTML = '<tr><td colspan="8" style="text-align:center;padding:24px;color:var(--text-muted);">No hay tickets</td></tr>';
      return;
    }
    const prioridadColors = { ALTA: 'var(--danger)', MEDIA: 'var(--warning)', BAJA: 'var(--success)' };
    const estadoColors = { ABIERTO: 'var(--danger)', EN_PROCESO: 'var(--warning)', RESUELTO: 'var(--success)', CERRADO: 'var(--text-muted)' };
    tbody.innerHTML = tickets.map(t => `
      <tr>
        <td style="font-size:11px;font-weight:600;">${escHtml(t.TICKET_NUM || t.TICKET_ID)}</td>
        <td style="font-size:11px;">${escHtml(t.TICKET_ASUNTO || '')}</td>
        <td style="font-size:11px;">${escHtml(t.TICKET_CATEGORIA || '')}</td>
        <td><span style="font-size:10px;padding:2px 8px;border-radius:10px;background:${prioridadColors[t.TICKET_PRIORIDAD] || 'var(--text-muted)'}22;color:${prioridadColors[t.TICKET_PRIORIDAD] || 'var(--text-muted)'};">${escHtml(t.TICKET_PRIORIDAD || '')}</span></td>
        <td><span style="font-size:10px;padding:2px 8px;border-radius:10px;background:${estadoColors[t.TICKET_ESTADO] || 'var(--text-muted)'}22;color:${estadoColors[t.TICKET_ESTADO] || 'var(--text-muted)'};">${escHtml(t.TICKET_ESTADO || '')}</span></td>
        <td style="font-size:11px;">${escHtml(t.TICKET_ASIGNADO_A || '-')}</td>
        <td style="font-size:10px;color:var(--text-muted);">${t.TICKET_FECHA_CREACION ? new Date(t.TICKET_FECHA_CREACION).toLocaleDateString() : ''}</td>
        <td><button class="btn btn-ghost btn-sm" onclick="viewTicket(${Number(t.TICKET_ID)})" style="font-size:10px;"><i class="fas fa-eye"></i></button></td>
      </tr>
    `).join('');
  } catch(e) { console.warn('Tickets load error:', e); }
}

async function viewTicket(id) {
  try {
    const r = await fetch(API_BASE + '/api/tickets/' + id, { headers: HEADERS });
    const data = await r.json();
    if (!data.success) return;
    const t = data.ticket;
    alert(`Ticket ${t.TICKET_NUM}\nAsunto: ${t.TICKET_ASUNTO}\nEstado: ${t.TICKET_ESTADO}\nPrioridad: ${t.TICKET_PRIORIDAD}\nDescripcion: ${t.TICKET_DESCRIPCION || '-'}\nRespuesta: ${t.TICKET_RESPUESTA || '-'}`);
  } catch(e) { console.warn('Ticket detail error:', e); }
}

async function createTicket() {
  const asunto = document.getElementById('ticket-asunto')?.value;
  const desc = document.getElementById('ticket-descripcion')?.value || '';
  const prioridad = document.getElementById('ticket-prioridad')?.value || 'MEDIA';
  const categoria = document.getElementById('ticket-categoria')?.value || 'GENERAL';
  if (!asunto) return alert('Asunto requerido');
  try {
    const r = await fetch(API_BASE + '/api/tickets', {
      method: 'POST', headers: HEADERS,
      body: JSON.stringify({ asunto, descripcion: desc, prioridad, categoria })
    });
    const data = await r.json();
    if (data.success) {
      if (typeof showToast === 'function') showToast('Ticket ' + data.ticket_num + ' creado', 'success');
      loadTickets();
      if (typeof closeModal === 'function') closeModal('modalNuevoTicket');
    }
  } catch(e) { console.warn('Create ticket error:', e); }
}

document.addEventListener('DOMContentLoaded', () => { setTimeout(loadTickets, 500); });

/* ==========================================
   CONFIG DEL TENANT (por data-cfg, no por posicion)
   ========================================== */
function leerCampoCfg(el){
  if(el.classList.contains('toggle'))return el.classList.contains('active');
  if(el.type==='number')return el.value===''?null:Number(el.value);
  return el.value;
}
function ponerCampoCfg(el,v){
  if(v===undefined||v===null)return;
  if(el.classList.contains('toggle'))el.classList.toggle('active',!!v);
  else el.value=v;
}
async function saveAdminConfig() {
  const config={};
  document.querySelectorAll('#section-config [data-cfg]').forEach(el=>{config[el.getAttribute('data-cfg')]=leerCampoCfg(el);});
  const result = await apiPost('/api/tenant/config', config);
  if (result && result.success) showToast('Configuracion guardada', 'success');
  else showToast((result&&result.error)||'Error al guardar', 'error');
}

let TENANT_CFG={};
async function loadAdminConfig() {
  try {
    const res = await fetch(API_BASE + '/api/tenant/config', { headers: HEADERS });
    if (!res.ok) return;
    const body = await res.json();
    TENANT_CFG = (body && body.data) || {};
    document.querySelectorAll('#section-config [data-cfg]').forEach(el=>ponerCampoCfg(el,TENANT_CFG[el.getAttribute('data-cfg')]));
    const can=TENANT_CFG.notif_canales||{}, ev=TENANT_CFG.notif_eventos||{};
    document.querySelectorAll('[data-notif]').forEach(el=>{
      const [tipo,k]=el.getAttribute('data-notif').split(':');
      const src=tipo==='canal'?can:ev;
      if(k in src)el.classList.toggle('active',!!src[k]);
    });
    loadPoliticaCancelacion();
  } catch(e) { /* sin config guardada se quedan los valores por defecto */ }
}
document.addEventListener('DOMContentLoaded', loadAdminConfig);

async function guardarNotificaciones(){
  const notif_canales={}, notif_eventos={};
  document.querySelectorAll('[data-notif]').forEach(el=>{
    const [tipo,k]=el.getAttribute('data-notif').split(':');
    (tipo==='canal'?notif_canales:notif_eventos)[k]=el.classList.contains('active');
  });
  const r=await apiPost('/api/tenant/config',{notif_canales,notif_eventos});
  if(r&&r.success){TENANT_CFG.notif_canales=notif_canales;TENANT_CFG.notif_eventos=notif_eventos;showToast('Preferencias de notificacion guardadas','success');}
  else showToast((r&&r.error)||'Error al guardar','error');
}

/* ==========================================
   POLITICA DE CANCELACION
   ========================================== */
function politicaActual(){
  const p=TENANT_CFG.cancel_policy||{};
  return {
    ventana_horas: p.ventana_horas!=null?Number(p.ventana_horas):2,
    penalizacion_pct: p.penalizacion_pct!=null?Number(p.penalizacion_pct):15,
    motivos: (p.motivos&&p.motivos.length)?p.motivos:['Cliente no disponible','Direccion incorrecta','Chofer en ruta','Solicitud del cliente','Clima adverso','Direccion no encontrada','Otro']
  };
}
function loadPoliticaCancelacion(){
  const p=politicaActual();
  const v=document.getElementById('pol-ventana');if(v)v.value=p.ventana_horas;
  const c=document.getElementById('pol-pct');if(c)c.value=p.penalizacion_pct;
  const m=document.getElementById('pol-motivos');if(m)m.value=p.motivos.join('\n');
}
async function guardarPoliticaCancelacion(){
  const cancel_policy={
    ventana_horas: Math.max(0,parseFloat(document.getElementById('pol-ventana').value)||0),
    penalizacion_pct: Math.min(100,Math.max(0,parseFloat(document.getElementById('pol-pct').value)||0)),
    motivos: document.getElementById('pol-motivos').value.split('\n').map(x=>x.trim()).filter(Boolean)
  };
  const r=await apiPost('/api/tenant/config',{cancel_policy});
  if(r&&r.success){TENANT_CFG.cancel_policy=cancel_policy;showToast('Politica actualizada','success');initCharts();}
  else showToast((r&&r.error)||'Error al guardar','error');
}
let pedidoACancelar=null;
function abrirCancelarPedido(id){
  const p=DB_PEDIDOS.find(x=>Number(x.PED_ID)===Number(id));
  if(!p){showToast('Pedido no encontrado','error');return;}
  pedidoACancelar=p;
  const pol=politicaActual();
  const fp=parseFecha(p.PED_FECHA_PEDIDO);
  const dentro=fp&&((Date.now()-fp.getTime())<=pol.ventana_horas*3600000);
  const monto=dentro?(Number(p.PED_COSTO_TOTAL||0)*pol.penalizacion_pct/100):0;
  document.getElementById('penaltyWindowText').textContent=dentro?'Este pedido esta dentro de la ventana de cancelacion ('+pol.ventana_horas+' h).':'Este pedido esta fuera de la ventana de cancelacion: sin penalizacion.';
  document.getElementById('penaltyPct').textContent=(dentro?pol.penalizacion_pct:0)+'%';
  document.getElementById('penaltyAmount').textContent=monto.toFixed(2);
  const sel=document.getElementById('cancel-motivo');
  sel.innerHTML='<option value="">Seleccionar...</option>'+pol.motivos.map(m=>'<option>'+escHtml(m)+'</option>').join('');
  document.getElementById('cancel-notas').value='';
  openModal('modalCancelarPedido');
}
async function confirmarCancelacion(){
  if(!pedidoACancelar)return;
  const motivo=document.getElementById('cancel-motivo').value;
  if(!motivo){showToast('Selecciona un motivo','error');return;}
  const notas=document.getElementById('cancel-notas').value.trim();
  const r=await apiPut('/api/pedidos/'+Number(pedidoACancelar.PED_ID)+'/estado',{estado:'CANCELADO',razon:motivo+(notas?' - '+notas:''),usuario:localStorage.getItem('user')||'admin'});
  if(r&&r.success){showToast('Pedido cancelado','success');closeModal('modalCancelarPedido');pedidoACancelar=null;renderPedidos();loadDashboard();initCharts();}
  else showToast((r&&r.error)||'No se pudo cancelar','error');
}

/* ==========================================
   EXPORTAR / REPORTES (descarga real)
   ========================================== */
async function exportarEntidad(entidad,formato,extra){
  const qs=new URLSearchParams(Object.assign({format:formato||'xlsx'},extra||{}));
  try{
    const resp=await fetch(API_BASE+'/api/export/'+encodeURIComponent(entidad)+'?'+qs.toString(),{headers:{'X-Emp-Id':HEADERS['X-Emp-Id']}});
    if(!resp.ok){
      let msg='No se pudo exportar';
      try{const j=await resp.json();msg=j.error||msg;}catch(e){}
      showToast(resp.status===404?'No hay datos para exportar':msg,'error');return;
    }
    const blob=await resp.blob();
    const cd=resp.headers.get('Content-Disposition')||'';
    const m=/filename=([^;]+)/.exec(cd);
    const name=m?m[1].replace(/"/g,'').trim():(entidad+'.'+(formato==='pdf'?'pdf':formato==='csv'?'csv':'xlsx'));
    const url=URL.createObjectURL(blob);
    const a=document.createElement('a');a.href=url;a.download=name;document.body.appendChild(a);a.click();a.remove();
    setTimeout(()=>URL.revokeObjectURL(url),1000);
    showToast('Descargado: '+name,'success');
  }catch(e){showToast('Error de conexion al exportar','error');}
}
function generarReporte(formato){
  const entidad=(document.getElementById('rep-entidad')||{}).value||'pedidos';
  const desde=(document.getElementById('rep-desde')||{}).value||'';
  const hasta=(document.getElementById('rep-hasta')||{}).value||'';
  if(desde&&hasta&&desde>hasta){showToast('La fecha inicio es posterior a la fecha fin','error');return;}
  const extra={};if(desde)extra.desde=desde;if(hasta)extra.hasta=hasta;
  exportarEntidad(entidad,formato,extra);
}
document.addEventListener('DOMContentLoaded',()=>{
  const hoy=new Date(), hace=new Date(Date.now()-6*86400000);
  const iso=d=>new Date(d.getTime()-d.getTimezoneOffset()*60000).toISOString().slice(0,10);
  const a=document.getElementById('rep-desde'),b=document.getElementById('rep-hasta');
  if(a&&!a.value)a.value=iso(hace);if(b&&!b.value)b.value=iso(hoy);
});

/* ==========================================
   NUEVO PEDIDO (POST /api/pedidos)
   ========================================== */
function abrirNuevoPedido(){
  const cli=document.getElementById('np-cliente');
  cli.innerHTML='<option value="">Sin cliente registrado</option>'+DB_CLIENTES.filter(c=>(c.CLI_ESTATUS||'ACTIVO')!=='INACTIVO').map(c=>'<option value="'+Number(c.CLI_ID)+'">'+escHtml(c.CLI_RAZON_SOCIAL||c.CLI_NOMBRE||('Cliente '+c.CLI_ID))+'</option>').join('');
  const ch=document.getElementById('np-chofer');
  ch.innerHTML='<option value="">Sin asignar</option>'+DB_CHOFERES.filter(c=>(c.CHO_ESTATUS||'ACTIVO')==='ACTIVO').map(c=>'<option value="'+Number(c.CHO_ID)+'">'+escHtml(((c.CHO_NOMBRE||'')+' '+(c.CHO_APELLIDO||'')).trim())+'</option>').join('');
  ['np-destinatario','np-telefono','np-email','np-origen','np-destino','np-colonia','np-ciudad','np-cp','np-fecha','np-notas'].forEach(id=>{const e=document.getElementById(id);if(e)e.value='';});
  document.getElementById('np-bultos').value=1;document.getElementById('np-peso').value=1;document.getElementById('np-monto').value=0;
  document.getElementById('np-prioridad').value='NORMAL';document.getElementById('np-pago').value='EFECTIVO';
  openModal('modalNuevoPedido');
}
function npClienteCambio(){
  const id=document.getElementById('np-cliente').value;
  const c=DB_CLIENTES.find(x=>String(x.CLI_ID)===id);
  if(!c)return;
  const set=(i,v)=>{const e=document.getElementById(i);if(e&&!e.value&&v)e.value=v;};
  set('np-destinatario',c.CLI_CONTACTO||c.CLI_RAZON_SOCIAL);set('np-telefono',c.CLI_TELEFONO);set('np-email',c.CLI_EMAIL);
  set('np-origen',c.CLI_DIRECCION);set('np-ciudad',c.CLI_CIUDAD);
}
async function crearPedidoAdmin(){
  const v=id=>(document.getElementById(id).value||'').trim();
  const destinatario=v('np-destinatario'), destino=v('np-destino');
  if(!destinatario||!destino){showToast('Destinatario y destino son obligatorios','error');return;}
  const btn=document.getElementById('np-guardar');btn.disabled=true;
  const body={
    cliId:v('np-cliente')?Number(v('np-cliente')):null, clienteNombre:destinatario, clienteTelefono:v('np-telefono'),
    clienteEmail:v('np-email'), origenDir:v('np-origen'), destinoDir:destino, destinoCol:v('np-colonia'),
    destinoCiudad:v('np-ciudad'), destinoCp:v('np-cp'), prioridad:v('np-prioridad')||'NORMAL',
    fechaEntregaEst:v('np-fecha')?v('np-fecha')+' 23:59:00':'', bultos:Math.max(1,parseInt(v('np-bultos'))||1),
    pesoKg:parseFloat(v('np-peso'))||0, costoTotal:parseFloat(v('np-monto'))||0, formaPago:v('np-pago')||'EFECTIVO',
    instrucciones:v('np-notas')
  };
  try{
    const r=await apiPost('/api/pedidos',body);
    if(!r||!r.success){showToast((r&&r.error)||'No se pudo crear el pedido','error');return;}
    const cho=v('np-chofer');
    if(cho&&r.ped_id){
      const a=await apiPost('/api/pedidos/'+Number(r.ped_id)+'/asignar',{cho_id:Number(cho),usuario:localStorage.getItem('user')||'admin'});
      if(!a||!a.success)showToast('Pedido creado, pero no se pudo asignar el chofer: '+((a&&a.error)||''),'error');
    }
    showToast('Pedido creado','success');closeModal('modalNuevoPedido');renderPedidos();loadDashboard();initCharts();
  }finally{btn.disabled=false;}
}

/* ==========================================
   CUENTA DE ACCESO DEL CHOFER (PUT /api/choferes/<id>/link-usuario)
   ========================================== */
let choferAVincular=null;
async function abrirLinkUsuario(choId){
  const c=DB_CHOFERES.find(x=>Number(x.CHO_ID)===Number(choId));if(!c)return;
  choferAVincular=c;
  if(!DB_USUARIOS.length){const r=await apiGet('/api/usuarios');DB_USUARIOS=r.data||[];}
  const usados=new Set(DB_CHOFERES.filter(x=>x.CHO_USU_ID&&Number(x.CHO_ID)!==Number(choId)).map(x=>String(x.CHO_USU_ID)));
  const opciones=DB_USUARIOS.filter(u=>(u.USU_ROL||'')==='chofer'&&!usados.has(String(u.USU_ID)));
  document.getElementById('link-chofer-nombre').textContent=((c.CHO_NOMBRE||'')+' '+(c.CHO_APELLIDO||'')).trim();
  const sel=document.getElementById('link-usuario-select');
  sel.innerHTML=opciones.length?opciones.map(u=>'<option value="'+Number(u.USU_ID)+'">'+escHtml((u.USU_NOMBRE||'')+' ('+(u.USU_USUARIO||'')+')')+'</option>').join(''):'<option value="">No hay usuarios con rol chofer disponibles</option>';
  if(c.CHO_USU_ID)sel.value=String(c.CHO_USU_ID);
  openModal('modalLinkUsuario');
}
async function guardarLinkUsuario(){
  const usu=document.getElementById('link-usuario-select').value;
  if(!usu||!choferAVincular){showToast('Selecciona un usuario con rol chofer','error');return;}
  const r=await apiPut('/api/choferes/'+Number(choferAVincular.CHO_ID)+'/link-usuario',{usu_id:Number(usu)});
  if(r&&r.success){showToast('Chofer vinculado a su cuenta de acceso','success');closeModal('modalLinkUsuario');renderChoferes();}
  else showToast((r&&r.error)||'No se pudo vincular','error');
}

/* ==========================================
   LINK DE SEGUIMIENTO PARA EL CLIENTE FINAL (POST /api/cliente-final)
   ========================================== */
async function generarTrackingLink(pedId){
  const r=await apiPost('/api/cliente-final',{pedId:Number(pedId)});
  if(!r||!r.success||!r.url){showToast((r&&r.error)||'No se pudo generar el link','error');return;}
  document.getElementById('tl-pedido').textContent=r.pedido||('#'+pedId);
  document.getElementById('tl-url').value=r.url;
  document.getElementById('tl-abrir').href=r.url;
  const p=DB_PEDIDOS.find(x=>Number(x.PED_ID)===Number(pedId));
  const tel=p&&p.PED_CLIENTE_TELEFONO?String(p.PED_CLIENTE_TELEFONO).replace(/\D/g,''):'';
  const texto='Sigue tu pedido '+(r.pedido||'')+' aqui: '+r.url;
  document.getElementById('tl-whatsapp').href='https://wa.me/'+(tel?(tel.length===10?'52'+tel:tel):'')+'?text='+encodeURIComponent(texto);
  openModal('modalTrackingLink');
}
function copiarTrackingLink(){
  const v=document.getElementById('tl-url').value;
  (navigator.clipboard?navigator.clipboard.writeText(v):Promise.reject()).then(()=>showToast('Link copiado','success')).catch(()=>{document.getElementById('tl-url').select();document.execCommand('copy');showToast('Link copiado','success');});
}

/* ==========================================
   MARCA (WHITE LABEL)
   ========================================== */
let CNAME_TARGET='';
async function loadMarca(){
  const r=await apiGet('/api/whitelabel/'+encodeURIComponent(HEADERS['X-Emp-Id']));
  if(!r||!r.success||!r.data)return;
  const b=r.data.branding||{};
  CNAME_TARGET=r.data.cname_target||'';
  const set=(id,v)=>{const e=document.getElementById(id);if(e&&v!=null)e.value=v;};
  set('wl-nombre',b.nombre||r.data.EMP_NOMBRE||'');set('wl-logo',b.logo_url||'');
  set('wl-color-primary',b.color_primary||'#4F46E5');set('wl-color-secondary',b.color_secondary||'#7C3AED');set('wl-color-bg',b.color_bg||'#F9FAFB');
  set('wl-footer',b.footer_text||'');set('wl-dominio',b.dominio||'');
  const t=document.getElementById('wl-tel-chofer');if(t)t.classList.toggle('active',!!r.data.tracking_mostrar_telefono_chofer);
  previewMarca();actualizarCname();
  if(window.LMBrand&&r.data.branding)LMBrand.apply(r.data.branding);
}
function previewMarca(){
  const g=id=>(document.getElementById(id)||{}).value||'';
  const head=document.getElementById('wl-prev-head');if(!head)return;
  head.style.background=safeColor(g('wl-color-primary'),'#4F46E5');
  document.getElementById('wl-prev-body').style.background=safeColor(g('wl-color-bg'),'#F9FAFB');
  document.getElementById('wl-prev-btn').style.background=safeColor(g('wl-color-secondary'),'#7C3AED');
  document.getElementById('wl-prev-nombre').textContent=g('wl-nombre')||'Tu empresa';
  const logo=g('wl-logo'), img=document.getElementById('wl-prev-logo');
  if(/^https:\/\//.test(logo)||/^data:image\//.test(logo)){img.src=logo;img.style.display='';}else{img.removeAttribute('src');img.style.display='none';}
}
function cargarLogoArchivo(input){
  const f=input.files&&input.files[0];if(!f)return;
  if(f.size>200*1024){showToast('El logo debe pesar maximo 200 KB','error');input.value='';return;}
  const rd=new FileReader();
  rd.onload=()=>{document.getElementById('wl-logo').value=rd.result;previewMarca();};
  rd.readAsDataURL(f);
}
function actualizarCname(){
  const box=document.getElementById('wl-cname');if(!box)return;
  const dom=((document.getElementById('wl-dominio')||{}).value||'').trim().toLowerCase().replace(/^https?:\/\//,'').split('/')[0];
  if(!dom){box.textContent='Opcional: usa tu propio dominio (p. ej. envios.tuempresa.com) para el login y el seguimiento de tus clientes.';return;}
  box.innerHTML='<strong>Pasos para activar '+escHtml(dom)+':</strong><br>'+
    '1. En el DNS de tu dominio crea un registro <code>CNAME</code>: <code>'+escHtml(dom)+'</code> &rarr; <code>'+escHtml(CNAME_TARGET||window.location.hostname)+'</code>.<br>'+
    '2. Guarda la marca aqui y abre un ticket en Soporte pidiendo activar el dominio (lo damos de alta en el servidor y se emite el certificado HTTPS).<br>'+
    '3. Cuando el DNS propague (minutos a 24 h), tus clientes veran tu marca en '+escHtml(dom)+'.';
}
async function guardarMarca(){
  const g=id=>((document.getElementById(id)||{}).value||'').trim();
  const body={nombre:g('wl-nombre'),logo_url:g('wl-logo'),color_primary:g('wl-color-primary'),color_secondary:g('wl-color-secondary'),
    color_bg:g('wl-color-bg'),footer_text:g('wl-footer'),dominio:g('wl-dominio')};
  const r=await apiPost('/api/whitelabel/config',body);
  if(!r||!r.success){showToast((r&&r.error)||'No se pudo guardar la marca','error');return;}
  const tel=document.getElementById('wl-tel-chofer');
  await apiPost('/api/tenant/config',{tracking_mostrar_telefono_chofer:!!(tel&&tel.classList.contains('active'))});
  showToast('Marca guardada','success');
  loadMarca();
}
document.addEventListener('DOMContentLoaded',()=>{setTimeout(loadMarca,300);});
