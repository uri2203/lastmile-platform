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
  renderPedidos();
}

/* ==========================================
   HELPERS
   ========================================== */
function statusBadge(s){
  const c={pendiente:'badge-warning',transito:'badge-info',entregado:'badge-success',cancelado:'badge-danger',fallido:'badge-danger',activo:'badge-success',inactivo:'badge-gray',mantenimiento:'badge-warning',timbrada:'badge-success',completado:'badge-success',fallido_pago:'badge-danger',timbrando:'badge-info',borrador:'badge-gray'};
  return '<span class="badge '+(c[s]||'badge-gray')+'">'+s+'</span>';
}
function planBadge(p){
  const c={Starter:'badge-gray',Pro:'badge-info',Enterprise:'badge-warning',admin:'badge-warning',operacion:'badge-info',chofer:'badge-success',cliente:'badge-gray'};
  return '<span class="badge '+(c[p]||'badge-gray')+'">'+p+'</span>';
}
function formatCurrency(v){return '$'+(parseFloat(v)||0).toLocaleString('es-MX',{minimumFractionDigits:0,maximumFractionDigits:0})}
function getTheme(){try{return typeof ThemeManager!=='undefined'?ThemeManager.get():'dark';}catch(e){return 'dark';}}
function openModal(id){const m=document.getElementById(id);if(m)m.classList.add('show')}
function closeModal(id){const m=document.getElementById(id);if(m)m.classList.remove('show')}
function showToast(msg,type){
  const c=document.querySelector('.toast-container');if(!c)return;
  const t=document.createElement('div');t.className='toast toast-'+(type||'info');t.innerHTML='<i class="fas fa-'+(type==='success'?'check-circle':type==='error'?'exclamation-circle':'info-circle')+'"></i> '+msg;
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
function loadDashboard(){
  apiGet(`/api/dashboard/${HEADERS['X-Emp-Id']}`).then(res=>{
    if(!res.success||!res.data)return;
    const d=res.data;
    const el=id=>document.getElementById(id);
    if(el('kpi-pedidos'))el('kpi-pedidos').textContent=d.PEDIDOS_HOY||0;
    if(el('kpi-entregas'))el('kpi-entregas').textContent=d.ENTREGAS_HOY||0;
    if(el('kpi-revenue'))el('kpi-revenue').textContent=formatCurrency(d.REVENUE_HOY||d.INGRESOS_HOY||0);
    if(el('kpi-choferes'))el('kpi-choferes').textContent=d.CHOFERES_ACTIVOS||0;
    if(el('kpi-tiempo'))el('kpi-tiempo').textContent=(d.TIEMPO_PROMEDIO||'28')+'m';
  }).catch(()=>{});

  // KPIs from pedidos
  apiGet('/api/pedidos').then(res=>{
    if(!res.data)return;
    DB_PEDIDOS=res.data;
    const el=id=>document.getElementById(id);
    const total=DB_PEDIDOS.length;
    const pendiente=DB_PEDIDOS.filter(p=>p.PED_ESTADO==='PENDIENTE'||p.PED_ESTADO==='pendiente').length;
    const transito=DB_PEDIDOS.filter(p=>p.PED_ESTADO==='EN_RUTA'||p.PED_ESTADO==='transito').length;
    const entregado=DB_PEDIDOS.filter(p=>p.PED_ESTADO==='ENTREGADO'||p.PED_ESTADO==='entregado').length;
    const cancelado=DB_PEDIDOS.filter(p=>p.PED_ESTADO==='CANCELADO'||p.PED_ESTADO==='cancelado').length;
    const revenue=DB_PEDIDOS.reduce((a,p)=>a+parseFloat(p.PED_TOTAL||p.total||0),0);
    if(el('ped-total'))el('ped-total').textContent=total;
    if(el('ped-pendiente'))el('ped-pendiente').textContent=pendiente;
    if(el('ped-transito'))el('ped-transito').textContent=transito;
    if(el('ped-entregado'))el('ped-entregado').textContent=entregado;
    if(el('kpi-revenue'))el('kpi-revenue').textContent=formatCurrency(revenue);
  }).catch(()=>{});
}

/* ==========================================
   PEDIDOS
   ========================================== */
function renderPedidos(){
  apiGet('/api/pedidos').then(res=>{
    if(!res.data)return;
    DB_PEDIDOS=res.data;
    let filtered=DB_PEDIDOS;
    if(pedStatusFilter){
      filtered=DB_PEDIDOS.filter(p=>(p.PED_ESTADO||'').toLowerCase()===pedStatusFilter.toLowerCase());
    }
    const tbody=document.getElementById('pedidosTableBody');
    if(!tbody)return;
    tbody.innerHTML=filtered.slice(0,50).map(p=>{
      const id=p.PED_ID||p.id;
      const folio=escHtml(p.PED_NUMERO||'PED-'+id);
      const cliente=escHtml(p.PED_CLIENTE_NOMBRE||'-');
      const destino=escHtml(p.PED_DESTINO_DIR||'-');
      const chofer=escHtml(p.CHOFER_ASIGNADO||'-');
      const estado=(p.PED_ESTADO||'pendiente').toLowerCase();
      const fecha=p.PED_FECHA_PEDIDO?new Date(p.PED_FECHA_PEDIDO).toLocaleDateString():'-';
      const total=p.PED_COSTO_TOTAL||0;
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
    '<div><label style="font-size:11px;color:var(--text-muted);text-transform:uppercase;">Bultos</label><div style="font-size:14px;">'+(p.PED_BULTOS||1)+'</div></div>'+
    '<div><label style="font-size:11px;color:var(--text-muted);text-transform:uppercase;">Peso (kg)</label><div style="font-size:14px;">'+(p.PED_PESO_KG||0)+'</div></div>'+
    '<div><label style="font-size:11px;color:var(--text-muted);text-transform:uppercase;">Costo Envio</label><div style="font-size:14px;font-weight:600;">'+formatCurrency(p.PED_COSTO_ENVIO||0)+'</div></div>'+
    '<div><label style="font-size:11px;color:var(--text-muted);text-transform:uppercase;">Costo Total</label><div style="font-size:14px;font-weight:600;">'+formatCurrency(p.PED_COSTO_TOTAL||0)+'</div></div>'+
    '<div><label style="font-size:11px;color:var(--text-muted);text-transform:uppercase;">Forma de Pago</label><div style="font-size:14px;">'+(p.PED_FORMA_PAGO||'-')+'</div></div>'+
    '<div><label style="font-size:11px;color:var(--text-muted);text-transform:uppercase;">Prioridad</label><div style="font-size:14px;">'+(p.PED_PRIORIDAD||'NORMAL')+'</div></div>'+
    '<div><label style="font-size:11px;color:var(--text-muted);text-transform:uppercase;">Fecha Pedido</label><div style="font-size:14px;">'+(p.PED_FECHA_PEDIDO?new Date(p.PED_FECHA_PEDIDO).toLocaleString():'-')+'</div></div>'+
    '<div><label style="font-size:11px;color:var(--text-muted);text-transform:uppercase;">Referencia</label><div style="font-size:14px;">'+(p.PED_REFERENCIA||'-')+'</div></div>'+
    '<div style="grid-column:span 2;"><label style="font-size:11px;color:var(--text-muted);text-transform:uppercase;">Descripcion</label><div style="font-size:14px;">'+(p.PED_DESCRIPCION||p.PED_INSTRUCCIONES||'Sin descripcion')+'</div></div>'+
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
      const veh=c.CHO_VEHICULO||c.CHF_VEHICULO||c.vehiculo||'-';
      const estado=(c.CHO_ESTATUS||c.CHF_ESTADO||c.estado||'ACTIVO');
      return '<tr>'+
        '<td style="font-weight:500;">'+full+'</td>'+
        '<td>'+tel+'</td>'+
        '<td>'+veh+'</td>'+
        '<td>'+statusBadge(estado.toLowerCase())+'</td>'+
        '<td><div style="display:flex;gap:4px;">'+
          '<button class="btn btn-ghost btn-sm" onclick="editarChofer('+id+')" title="Editar"><i class="fas fa-pen" style="font-size:10px;"></i></button>'+
          '<button class="btn btn-ghost btn-sm" onclick="eliminarChofer('+id+',\''+full.replace(/'/g,"\\'")+'\')" title="Eliminar" style="color:var(--danger,#ef4444);"><i class="fas fa-trash" style="font-size:10px;"></i></button>'+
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
  inputs[0].value=c.CHO_NOMBRE||'';
  inputs[1].value=c.CHO_TELEFONO||'';
  inputs[2].value=c.CHO_LICENCIA||'';
  inputs[3].value='';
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
  const data={nombre:nombre,telefono:telefono,licencia:licencia,email:email,estatus:estatus};
  const editingId=modal.getAttribute('data-editing');
  const isEdit=editingId&&editingId!=='';
  const promise=isEdit?apiPut('/api/choferes/'+editingId,data):apiPost('/api/choferes',data);
  promise.then(res=>{
    if(res.success){showToast(isEdit?'Chofer actualizado':'Chofer creado','success');closeModal('modalNuevoChofer');modal.removeAttribute('data-editing');renderChoferes();}
    else showToast(res.error||'Error al guardar','error');
  });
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
        '<td style="font-weight:500;color:var(--accent);">'+unidad+'</td>'+
        '<td>'+placa+'</td>'+
        '<td>'+tipo+'</td>'+
        '<td>'+marca+' '+modelo+'</td>'+
        '<td>'+Number(km).toLocaleString()+'</td>'+
        '<td>'+statusBadge(estado.toLowerCase())+'</td>'+
        '<td><div style="display:flex;gap:4px;">'+
          '<button class="btn btn-ghost btn-sm" onclick="editarVehiculo('+id+')" title="Editar"><i class="fas fa-pen" style="font-size:10px;"></i></button>'+
        '</div></td></tr>';
    }).join('');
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
          '<button class="btn btn-ghost btn-sm" onclick="editarCliente('+id+')" title="Editar"><i class="fas fa-pen" style="font-size:10px;"></i></button>'+
          '<button class="btn btn-ghost btn-sm" onclick="eliminarCliente('+id+',\''+nombre.replace(/'/g,"\\'")+'\')" title="Eliminar" style="color:var(--danger,#ef4444);"><i class="fas fa-trash" style="font-size:10px;"></i></button>'+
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
  const set=(id,v)=>{const el=document.getElementById(id);if(el)el.value=v||'';};
  set('cliCp',c.CLI_CP);
  set('cliRegimen',c.CLI_REGIMEN_FISCAL);
  set('cliUsoCfdi',c.CLI_USO_CFDI);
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
  const val=id=>{const el=document.getElementById(id);return el?el.value.trim():'';};
  const cp=val('cliCp');
  if(cp&&!/^[0-9]{5}$/.test(cp)){showToast('El codigo postal son 5 digitos','error');return;}
  // Con RFC pero sin regimen ni CP, el SAT rechaza su factura al timbrarla.
  if(rfc&&!['XAXX010101000','XAXX010101010'].includes(rfc.toUpperCase())&&(!val('cliRegimen')||!cp)){
    showToast('Para facturarle necesitas su regimen fiscal y su codigo postal','error');return;}
  const data={razon_social:razon,rfc:rfc,contacto:contacto,email:email,telefono:telefono,
    cp:cp,regimen_fiscal:val('cliRegimen'),uso_cfdi:val('cliUsoCfdi')};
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
   FACTURAS CFDI  (campos reales del API: FAC_*)
   ========================================== */
function cfdiMoney(v){return '$'+(parseFloat(v)||0).toLocaleString('es-MX',{minimumFractionDigits:2,maximumFractionDigits:2})}
function cfdiBadge(estado,modo){
  const e=(estado||'PENDIENTE').toUpperCase();
  const c={PENDIENTE:'badge-warning',TIMBRADA:'badge-success',CANCELADA:'badge-danger',CANCELACION_PENDIENTE:'badge-info',POR_CONFIRMAR:'badge-warning'};
  const txt={CANCELACION_PENDIENTE:'cancelacion pendiente',POR_CONFIRMAR:'por confirmar'}[e]||e.toLowerCase();
  let h='<span class="badge '+(c[e]||'badge-gray')+'">'+escHtml(txt)+'</span>';
  if(modo==='PRUEBA'||modo==='SANDBOX')h+=' <span class="badge badge-danger" title="Sin validez fiscal">PRUEBA</span>';
  return h;
}
function cfdiDescargar(id,fmt){
  fetch(API_BASE+'/api/cfdi/facturas/'+id+'/'+fmt).then(r=>{
    if(!r.ok)return r.json().then(j=>{throw new Error(j.error||'No disponible')});
    const cd=r.headers.get('Content-Disposition')||'';const m=cd.match(/filename="([^"]+)"/);
    return r.blob().then(b=>({b:b,n:m?m[1]:('factura-'+id+'.'+fmt)}));
  }).then(o=>{const a=document.createElement('a');a.href=URL.createObjectURL(o.b);a.download=o.n;document.body.appendChild(a);a.click();setTimeout(()=>{URL.revokeObjectURL(a.href);a.remove();},500);})
    .catch(e=>showToast(escHtml(e.message),'error'));
}
function exportarXMLCFDI(){
  fetch(API_BASE+'/api/cfdi/facturas/export-xml').then(r=>{if(!r.ok)throw new Error('No se pudo exportar');return r.blob();})
    .then(b=>{const a=document.createElement('a');a.href=URL.createObjectURL(b);a.download='facturas-cfdi.zip';document.body.appendChild(a);a.click();setTimeout(()=>{URL.revokeObjectURL(a.href);a.remove();},500);})
    .catch(e=>showToast(e.message,'error'));
}
function renderCFDIModo(){
  const el=document.getElementById('cfdi-modo-banner');if(!el)return;
  apiGet('/api/cfdi/status').then(res=>{
    const d=(res&&res.data)||{};
    if(!res.success){el.innerHTML='';return;}
    if(d.mode==='mock'){el.innerHTML='<div class="card" style="border-left:3px solid var(--danger);padding:12px 16px;margin-bottom:16px;font-size:13px;"><strong style="color:var(--danger);">Modo PRUEBA:</strong> no hay llave de FacturAPI. Las facturas que timbres aqui NO se envian al SAT y no tienen validez fiscal. Configura tu llave en Configuracion fiscal.</div>';}
    else if(d.mode==='test'){el.innerHTML='<div class="card" style="border-left:3px solid var(--warning);padding:12px 16px;margin-bottom:16px;font-size:13px;"><strong style="color:var(--warning);">Llave de pruebas de FacturAPI:</strong> se timbra con certificados de prueba (sin validez fiscal).'+(d.ok?'':' '+escHtml(d.message||''))+'</div>';}
    else if(d.ok===false){el.innerHTML='<div class="card" style="border-left:3px solid var(--danger);padding:12px 16px;margin-bottom:16px;font-size:13px;">FacturAPI: '+escHtml(d.message||'error de conexion')+'</div>';}
    else{el.innerHTML='';}
  });
}
function renderCFDI(){
  renderCFDIModo();
  apiGet('/api/cfdi/facturas').then(res=>{
    if(!res.data)return;
    DB_FACTURAS=res.data;
    const tbody=document.getElementById('cfdiTableBody');
    const el=id=>document.getElementById(id);
    const est=f=>(f.FAC_ESTATUS||'PENDIENTE').toUpperCase();
    const reales=DB_FACTURAS.filter(f=>!f.PRUEBA);
    if(el('cfdi-timbradas'))el('cfdi-timbradas').textContent=DB_FACTURAS.filter(f=>est(f)==='TIMBRADA').length;
    if(el('cfdi-pendientes'))el('cfdi-pendientes').textContent=DB_FACTURAS.filter(f=>['PENDIENTE','POR_CONFIRMAR'].includes(est(f))).length;
    if(el('cfdi-canceladas'))el('cfdi-canceladas').textContent=DB_FACTURAS.filter(f=>['CANCELADA','CANCELACION_PENDIENTE'].includes(est(f))).length;
    // Total facturado: solo timbradas con validez fiscal (las de PRUEBA no suman)
    if(el('cfdi-total'))el('cfdi-total').textContent=cfdiMoney(reales.filter(f=>est(f)==='TIMBRADA').reduce((a,f)=>a+parseFloat(f.FAC_TOTAL||0),0));
    if(!tbody)return;
    if(!DB_FACTURAS.length){tbody.innerHTML='<tr><td colspan="8" style="text-align:center;color:var(--text-muted);padding:24px;">Sin facturas. Usa "Nueva factura".</td></tr>';return;}
    tbody.innerHTML=DB_FACTURAS.slice(0,50).map(f=>{
      const id=parseInt(f.FAC_ID,10);
      const e=est(f);
      const folio=(f.FAC_SERIE||'')+'-'+(f.FAC_FOLIO||id);
      const uuid=(f.FAC_UUID||'').substring(0,8);
      const fecha=String(f.FAC_FECHA_TIMBRADO||f.FAC_FECHA_EMISION||'-').substring(0,16);
      const msg=f.FAC_MENSAJE_PAC&&e==='PENDIENTE'?'<div style="font-size:10px;color:var(--danger);max-width:220px;">'+escHtml(f.FAC_MENSAJE_PAC)+'</div>':'';
      let acc='';
      if(e==='PENDIENTE')acc+='<button class="btn btn-success btn-sm" onclick="timbrarCFDI('+id+')" title="Timbrar"><i class="fas fa-stamp" style="font-size:10px;"></i></button>';
      if(e==='POR_CONFIRMAR')acc+='<button class="btn btn-ghost btn-sm" onclick="timbrarCFDI('+id+',true)" title="Reintentar timbrado (verifica antes en FacturAPI)"><i class="fas fa-redo" style="font-size:10px;"></i></button>';
      if(['TIMBRADA','CANCELADA','CANCELACION_PENDIENTE'].includes(e)){
        acc+='<button class="btn btn-ghost btn-sm" onclick="cfdiDescargar('+id+',\'pdf\')" title="PDF"><i class="fas fa-file-pdf" style="font-size:10px;"></i></button>';
        acc+='<button class="btn btn-ghost btn-sm" onclick="cfdiDescargar('+id+',\'xml\')" title="XML"><i class="fas fa-file-code" style="font-size:10px;"></i></button>';
      }
      if(e==='TIMBRADA')acc+='<button class="btn btn-danger btn-sm" onclick="cancelarCFDI('+id+')" title="Cancelar"><i class="fas fa-ban" style="font-size:10px;"></i></button>';
      if(e==='CANCELACION_PENDIENTE')acc+='<button class="btn btn-ghost btn-sm" onclick="refrescarCFDI('+id+')" title="Consultar estado de la cancelacion"><i class="fas fa-sync" style="font-size:10px;"></i></button>';
      return '<tr>'+
        '<td style="font-weight:500;color:var(--accent);">'+escHtml(folio)+'</td>'+
        '<td style="font-size:11px;font-family:monospace;">'+escHtml(uuid||'Sin timbrar')+'</td>'+
        '<td>'+escHtml(f.FAC_RECEPTOR_RAZON||'-')+msg+'</td>'+
        '<td>'+escHtml(f.FAC_RECEPTOR_RFC||'-')+'</td>'+
        '<td style="font-weight:500;">'+cfdiMoney(f.FAC_TOTAL)+'</td>'+
        '<td>'+escHtml(fecha)+'</td>'+
        '<td>'+cfdiBadge(e,f.FAC_MODO)+'</td>'+
        '<td><div style="display:flex;gap:4px;">'+acc+'</div></td></tr>';
    }).join('');
  }).catch(()=>showToast('Error cargando facturas','error'));
}

/* Catalogos del SAT: se piden al servidor para no copiar las claves a mano. */
var CATALOGOS_SAT=null;
function cargarCatalogosSAT(){
  if(CATALOGOS_SAT)return Promise.resolve(CATALOGOS_SAT);
  return apiGet('/api/cfdi/catalogos-sat').then(res=>{
    CATALOGOS_SAT=res.data||null;
    return CATALOGOS_SAT;
  }).catch(()=>null);
}

function llenarSelectSAT(id,claves,vacio){
  const sel=document.getElementById(id);
  if(!sel||!claves)return;
  const actual=sel.value;
  sel.innerHTML=(vacio?'<option value="">'+vacio+'</option>':'')+
    Object.keys(claves).map(k=>'<option value="'+escHtml(k)+'">'+escHtml(k+' - '+claves[k])+'</option>').join('');
  if(actual)sel.value=actual;
}

function renderEmpresaFiscal(){
  cargarCatalogosSAT().then(cat=>{
    if(cat){
      llenarSelectSAT('fiscRegimen',cat.regimenes,'Selecciona...');
      llenarSelectSAT('cliRegimen',cat.regimenes,'Sin datos fiscales');
      llenarSelectSAT('cliUsoCfdi',cat.usos_cfdi,'G03 por defecto');
    }
    return apiGet('/api/cfdi/empresa-fiscal');
  }).then(res=>{
    const d=(res&&res.data)||{};CFDI_EMISOR=d;
    const set=(id,v)=>{const el=document.getElementById(id);if(el)el.value=v||'';};
    set('fiscRfc',d.FISC_RFC);
    set('fiscRazon',d.FISC_RAZON_SOCIAL);
    set('fiscRegimen',d.FISC_REGIMEN_FISCAL);
    set('fiscCp',d.FISC_CODIGO_POSTAL);
    set('fiscEmail',d.FISC_EMAIL);
    set('fiscClave',d.FISC_CLAVE_PROD_SERV||'78102203');
    set('fiscUnidad',d.FISC_CLAVE_UNIDAD||'E48');
    set('fiscDesc',d.FISC_DESCRIPCION_SERVICIO);
  }).catch(()=>{});
}

function saveEmpresaFiscal(){
  const val=id=>{const el=document.getElementById(id);return el?el.value.trim():'';};
  const rfc=val('fiscRfc').toUpperCase(), razon=val('fiscRazon');
  const regimen=val('fiscRegimen'), cp=val('fiscCp');
  if(!rfc||!razon){showToast('RFC y razon social son obligatorios','error');return;}
  if(!regimen){showToast('Elige tu regimen fiscal, tal como aparece en tu constancia','error');return;}
  if(!/^[0-9]{5}$/.test(cp)){showToast('El codigo postal son 5 digitos','error');return;}
  const d=CFDI_EMISOR||{};
  apiPut('/api/cfdi/empresa-fiscal',{rfc:rfc,razonSocial:razon,regimenFiscal:regimen,
    codigoPostal:cp,email:val('fiscEmail'),
    claveProdServ:val('fiscClave'),claveUnidad:val('fiscUnidad'),descripcionServicio:val('fiscDesc'),
    colonia:d.FISC_COLONIA,calle:d.FISC_CALLE,numeroExterior:d.FISC_NUMERO_EXTERIOR,municipio:d.FISC_MUNICIPIO,
    estado:d.FISC_ESTADO,telefono:d.FISC_TELEFONO,
    tipoPersona:rfc.length===12?'M':'F'}).then(res=>{
    if(res.success){showToast('Datos fiscales guardados; ya puedes timbrar','success');renderEmpresaFiscal();}
    else showToast(escHtml(res.error||'Error al guardar'),'error');
  });
}

function timbrarCFDI(id,forzar){
  if(forzar&&!confirm('El PAC no confirmo el timbrado anterior. Verificaste en FacturAPI que no existe? Reintentar?'))return;
  apiPost('/api/cfdi/facturas/'+id+'/timbrar',forzar?{forzar:true}:{}).then(res=>{
    if(res.success){showToast(escHtml(res.message||'Factura timbrada'),res.mode==='mock'||res.mode==='test'?'info':'success');renderCFDI();}
    else{showToast(escHtml(res.error||'Error al timbrar'),'error');renderCFDI();}
  });
}
function cancelarCFDI(id){
  const m=document.getElementById('modalCancelarCFDI');if(!m)return;
  m.setAttribute('data-fac',id);
  const sel=document.getElementById('cfdiCancelMotivo');if(sel)sel.value='02';
  const sus=document.getElementById('cfdiCancelSustituye');
  if(sus){sus.innerHTML='<option value="">Selecciona la factura que la sustituye...</option>'+DB_FACTURAS.filter(f=>(f.FAC_ESTATUS||'')==='TIMBRADA'&&parseInt(f.FAC_ID,10)!==id).map(f=>'<option value="'+parseInt(f.FAC_ID,10)+'">'+escHtml((f.FAC_SERIE||'')+'-'+(f.FAC_FOLIO||'')+' '+(f.FAC_RECEPTOR_RAZON||''))+'</option>').join('');}
  cfdiMotivoCambio();openModal('modalCancelarCFDI');
}
function cfdiMotivoCambio(){
  const w=document.getElementById('cfdiCancelSustWrap');const sel=document.getElementById('cfdiCancelMotivo');
  if(w&&sel)w.style.display=sel.value==='01'?'block':'none';
}
function confirmarCancelarCFDI(){
  const m=document.getElementById('modalCancelarCFDI');const id=parseInt(m.getAttribute('data-fac'),10);
  const motivo=document.getElementById('cfdiCancelMotivo').value;
  const body={motivo:motivo};
  if(motivo==='01'){const s=document.getElementById('cfdiCancelSustituye').value;if(!s){showToast('El motivo 01 requiere la factura que la sustituye','error');return;}body.sustituyeFacId=parseInt(s,10);}
  apiPost('/api/cfdi/facturas/'+id+'/cancelar',body).then(res=>{
    if(res.success||res.estatus){showToast(escHtml(res.message||'Solicitud enviada'),res.success?'success':'error');closeModal('modalCancelarCFDI');renderCFDI();}
    else showToast(escHtml(res.error||'Error al cancelar'),'error');
  });
}
function refrescarCFDI(id){
  apiPost('/api/cfdi/facturas/'+id+'/estado',{}).then(res=>{
    if(res.success){showToast('Estado: '+escHtml(res.estatus),'info');renderCFDI();}else showToast(escHtml(res.error||'Error'),'error');
  });
}
/* --- Datos fiscales del emisor: una sola tarjeta (renderEmpresaFiscal / saveEmpresaFiscal) --- */
var CFDI_EMISOR=null;
function cargarEmisorCFDI(){renderEmpresaFiscal();}
function guardarEmisorCFDI(){saveEmpresaFiscal();}
/* --- Alta de factura: desde pedido entregado o manual --- */
function nuevaFacturaCFDI(){
  const body=document.getElementById('cfdiConceptosBody');if(body)body.innerHTML='';
  ['cfdiRfc','cfdiRazon','cfdiCp','cfdiEmail','cfdiNotas'].forEach(i=>{const e=document.getElementById(i);if(e)e.value='';});
  const r=document.getElementById('cfdiRegimen');if(r)r.value='601';
  const u=document.getElementById('cfdiUso');if(u)u.value='G03';
  document.getElementById('cfdiOrigen').value='pedido';cfdiOrigenCambio();
  const sel=document.getElementById('cfdiPedido');
  sel.innerHTML='<option value="">Cargando pedidos entregados...</option>';
  apiGet('/api/pedidos?estado=ENTREGADO&limite=200').then(res=>{
    const ya=new Set(DB_FACTURAS.filter(f=>['PENDIENTE','TIMBRADA','CANCELACION_PENDIENTE','POR_CONFIRMAR'].includes((f.FAC_ESTATUS||'').toUpperCase())).map(f=>String(f.FAC_PED_ID)));
    const peds=(res.data||[]).filter(p=>!ya.has(String(p.PED_ID)));
    sel.innerHTML=peds.length?'<option value="">Selecciona un pedido...</option>'+peds.map(p=>'<option value="'+parseInt(p.PED_ID,10)+'">'+escHtml((p.PED_NUMERO||('#'+p.PED_ID))+' - '+(p.PED_CLIENTE_NOMBRE||'')+' - '+cfdiMoney(p.PED_COSTO_TOTAL))+'</option>').join(''):'<option value="">No hay pedidos entregados sin factura</option>';
  });
  cfdiAgregarConcepto();
  openModal('modalNuevaFacturaCFDI');
}
function cfdiOrigenCambio(){
  const manual=document.getElementById('cfdiOrigen').value==='manual';
  document.getElementById('cfdiPedidoWrap').style.display=manual?'none':'block';
  document.getElementById('cfdiConceptosWrap').style.display=manual?'block':'none';
}
function cfdiRfcCambio(){
  const rfc=(document.getElementById('cfdiRfc').value||'').trim().toUpperCase();
  const gen=!rfc||rfc.startsWith('XAXX')||rfc.startsWith('XEXX');
  ['cfdiRegimen','cfdiUso','cfdiCp'].forEach(i=>{const e=document.getElementById(i);if(e)e.disabled=gen;});
}
function cfdiAgregarConcepto(){
  const body=document.getElementById('cfdiConceptosBody');if(!body)return;
  const tr=document.createElement('tr');
  tr.innerHTML='<td><input class="input cfdi-c-desc" placeholder="Descripcion"></td><td><input class="input cfdi-c-cant" type="number" min="0.01" step="0.01" value="1" style="width:70px"></td><td><input class="input cfdi-c-precio" type="number" min="0.01" step="0.01" placeholder="0.00" style="width:100px"></td><td><select class="input cfdi-c-iva" style="width:80px"><option value="0.16">16%</option><option value="0.08">8%</option><option value="0">0%</option></select></td><td><button class="btn btn-ghost btn-sm" onclick="this.closest(\'tr\').remove()"><i class="fas fa-times"></i></button></td>';
  body.appendChild(tr);
}
function guardarFacturaCFDI(timbrar){
  const origen=document.getElementById('cfdiOrigen').value;
  const v=id=>(document.getElementById(id).value||'').trim();
  const data={receptorRfc:v('cfdiRfc').toUpperCase(),receptorRazon:v('cfdiRazon'),receptorRegimen:v('cfdiRegimen'),receptorUsoCfdi:v('cfdiUso'),receptorCp:v('cfdiCp'),receptorEmail:v('cfdiEmail'),formaPago:v('cfdiFormaPago'),metodoPago:v('cfdiMetodoPago'),notas:v('cfdiNotas')};
  if(origen==='pedido'){
    const p=v('cfdiPedido');if(!p){showToast('Selecciona un pedido','error');return;}
    data.pedId=parseInt(p,10);
  }else{
    data.ivaIncluido=document.getElementById('cfdiIvaIncluido').checked;
    data.conceptos=[...document.querySelectorAll('#cfdiConceptosBody tr')].map(tr=>({descripcion:tr.querySelector('.cfdi-c-desc').value.trim(),cantidad:parseFloat(tr.querySelector('.cfdi-c-cant').value),precioUnitario:parseFloat(tr.querySelector('.cfdi-c-precio').value),tasaIva:parseFloat(tr.querySelector('.cfdi-c-iva').value)}));
    if(!data.conceptos.length){showToast('Agrega al menos un concepto','error');return;}
  }
  if(!data.formaPago)delete data.formaPago;
  apiPost('/api/cfdi/facturas',data).then(res=>{
    if(!res.success){showToast(escHtml(res.error||'No se pudo crear la factura'),'error');return;}
    closeModal('modalNuevaFacturaCFDI');
    showToast(escHtml(res.message+' - total '+cfdiMoney(res.total)),'success');
    if(timbrar&&res.fac_id)timbrarCFDI(res.fac_id);else renderCFDI();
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

    const estados = {ACTIVA: ['Activa', 'var(--success)'], TRIAL: ['Prueba gratis', 'var(--accent)'],
      EN_MORA: ['Pago pendiente', 'var(--warning)'], SUSPENDIDA: ['Pausada por falta de pago', 'var(--danger)'],
      CANCELADA: ['Cancelada', 'var(--danger)']};
    const est = estados[billingData.estado_suscripcion] || ['Sin suscripcion', 'var(--warning)'];
    let estTxt = est[0];
    if (billingData.cancelar_al_fin && billingData.estado_suscripcion === 'ACTIVA') estTxt = 'Activa (no se renovara)';
    if (statusDot) statusDot.style.background = est[1];
    if (statusText) statusText.textContent = estTxt;

    const metodo = billingData.metodo_pago ? ' · ' + billingData.metodo_pago : '';
    if (fechaInicio) fechaInicio.textContent = 'Vigente hasta: ' + (billingData.fecha_fin || '--') + metodo;
    if (proximoCobro) proximoCobro.textContent = billingData.renovacion_automatica
      ? 'Proximo cobro automatico: ' + (billingData.proximo_cobro || '--')
      : 'Total pagado: ' + formatCurrency(billingData.monto_completado || 0);

    const btnPortal = document.getElementById('billing-btn-portal');
    if (btnPortal) btnPortal.style.display = billingData.tarjeta_registrada ? '' : 'none';
    const btnReanudar = document.getElementById('billing-btn-reanudar');
    if (btnReanudar) btnReanudar.style.display = billingData.cancelar_al_fin ? '' : 'none';

    const alerta = document.getElementById('billing-alerta');
    const lic = billingData.licencia || {};
    if (alerta) {
      if (!lic.ok && lic.mensaje) {
        alerta.style.display = '';
        alerta.textContent = lic.mensaje + (lic.pagable ? ' Usa "Pagar ahora" para reactivar tu cuenta al momento.' : '');
      } else if (billingData.estado_suscripcion === 'EN_MORA') {
        alerta.style.display = '';
        alerta.textContent = 'No pudimos cobrar tu plan. Reintentaremos en los proximos dias; actualiza tu tarjeta para evitar la pausa de tu cuenta.';
      } else {
        alerta.style.display = 'none';
      }
    }

    // Usage - real data from API (null = ilimitado)
    const lim = v => (v === null || v === undefined) ? '∞' : v;
    if (usoPedidos) usoPedidos.textContent = (billingData.pedidos_usados || 0) + '/' + lim(billingData.limite_pedidos_mes);
    if (usoChoferes) usoChoferes.textContent = (billingData.choferes || 0) + '/' + lim(billingData.limite_choferes);
    if (usoUsuarios) usoUsuarios.textContent = (billingData.usuarios || 0) + '/' + lim(billingData.limite_usuarios);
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
        '<td>' + fecha + '</td>' +
        '<td style="font-weight:500;color:var(--success);">' + monto + '</td>' +
        '<td>' + metodo + '</td>' +
        '<td>' + ref + '</td>' +
        '<td>' + statusBadge(estatus) + '</td>' +
        '</tr>';
    }).join('');
  }).catch(() => {});

  // Planes desde la fuente unica (SAAS_PLANES)
  apiGet('/api/billing/planes').then(res => {
    if (res.success && Array.isArray(res.data) && res.data.length) renderPlanesBilling(res.data);
  }).catch(() => {});

  // Init charts
  initBillingCharts();
}

function renderPlanesBilling(planes) {
  const el = document.getElementById('billing-planes');
  if (!el) return;
  const t = v => (typeof escHtml === 'function') ? escHtml(String(v)) : String(v).replace(/[<>&"']/g, '');
  const n = v => (v === null || v === undefined) ? 'Ilimitados' : Number(v).toLocaleString('es-MX');
  const actual = billingData && billingData.plan_actual;
  el.innerHTML = planes.map(p => {
    const esActual = p.id === actual;
    return '<div class="plan-card' + (esActual ? ' featured' : '') + '">' +
      '<h3 style="font-size:15px;font-weight:600;margin-bottom:4px;">' + t(p.name) + '</h3>' +
      '<div style="font-size:28px;font-weight:600;">' + formatCurrency(p.price_mxn) +
      '<span style="font-size:12px;color:var(--text-muted);font-weight:400;">/mes</span></div>' +
      '<div style="text-align:left;font-size:12px;color:var(--text-secondary);line-height:2.2;margin-top:12px;">' +
      '<div>' + n(p.max_pedidos_mes) + ' pedidos/mes</div>' +
      '<div>' + n(p.max_choferes) + ' choferes</div>' +
      '<div>' + n(p.max_usuarios) + ' usuarios</div></div>' +
      '<div style="margin-top:16px;padding-top:16px;border-top:1px solid var(--border-primary);">' +
      '<button class="btn ' + (esActual ? 'btn-ghost' : 'btn-primary') + '" style="width:100%;" onclick="selectPlan(\'' + t(p.id) + '\')">' +
      (esActual ? 'Pagar / renovar' : 'Seleccionar') + '</button></div></div>';
  }).join('');
}

/* Elige como pagar y abre el checkout real. La suscripcion se activa sola
   cuando la pasarela confirma el pago (webhook). */
function elegirMetodoPago() {
  const opcion = prompt('Como quieres pagar?\n' +
    '1 = Tarjeta (se renueva sola cada mes)\n' +
    '2 = OXXO (pago en efectivo de 1 mes)\n' +
    '3 = Mercado Pago (pago de 1 mes)\n' +
    '4 = Mercado Pago (se renueva sola cada mes)', '1');
  const mapa = {
    '1': {provider: 'stripe', metodo: 'card'},
    '2': {provider: 'stripe', metodo: 'oxxo'},
    '3': {provider: 'mercadopago', recurrente: false},
    '4': {provider: 'mercadopago', recurrente: true}
  };
  return mapa[(opcion || '').trim()] || null;
}

function iniciarCheckout(planName) {
  const metodo = elegirMetodoPago();
  if (!metodo) return;
  apiPost('/api/billing/checkout', Object.assign({ plan: planName }, metodo)).then(res => {
    if (!res.success) { showToast(res.error || 'No se pudo iniciar el pago', 'error'); return; }
    if (res.checkout_url) { window.location.href = res.checkout_url; return; }
    showToast(res.message || 'Plan actualizado', 'success');
    loadBilling();
  }).catch(() => showToast('Error de conexion', 'error'));
}

function abrirPortalPago() {
  apiPost('/api/billing/portal', {}).then(res => {
    if (res.success && res.portal_url) window.location.href = res.portal_url;
    else showToast(res.error || 'No se pudo abrir el portal de pago', 'error');
  }).catch(() => showToast('Error de conexion', 'error'));
}

function reanudarSuscripcion() {
  apiPost('/api/billing/reanudar', {}).then(res => {
    showToast(res.success ? (res.message || 'Renovacion reactivada') : (res.error || 'Error'), res.success ? 'success' : 'error');
    loadBilling();
  }).catch(() => showToast('Error de conexion', 'error'));
}

/* Cuenta vencida o pausada por falta de pago: el login manda aqui (#billing). */
(function abrirBillingSiHaceFalta() {
  const params = new URLSearchParams(window.location.search);
  const pendiente = window.location.hash === '#billing' || sessionStorage.getItem('lm_billing_only') === '1';
  if (!pendiente && !params.get('billing')) return;
  const ir = () => {
    const nav = document.querySelector('.nav-item[data-section="billing"]');
    if (nav) nav.click();
    loadBilling();
    if (params.get('billing') === 'success') showToast('Pago enviado. Tu plan se activa en cuanto la pasarela lo confirme.', 'success');
    if (params.get('billing') === 'cancel') showToast('Pago cancelado', 'info');
  };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', ir); else setTimeout(ir, 0);
})();

function selectPlan(planName) {
  if (!confirm('Deseas contratar o cambiar al plan ' + planName + '?')) return;
  iniciarCheckout(planName);
}

function cancelarSuscripcion() {
  if (!confirm('Seguro que deseas cancelar la renovacion? Tu plan sigue activo hasta el final del periodo pagado.')) return;

  apiPost('/api/billing/cancelar', {}).then(res => {
    if (res.success) {
      showToast(res.message || 'Renovacion cancelada', 'success');
      loadBilling();
    } else {
      showToast(res.error || 'Error cancelando', 'error');
    }
  }).catch(() => showToast('Error de conexion', 'error'));
}

function openUpgradeModal() {
  const el = document.getElementById('billing-planes');
  if (el) el.scrollIntoView({ behavior: 'smooth' });
  showToast('Elige un plan de la lista', 'info');
}

/* Pagar la mensualidad del plan actual (tambien reactiva una cuenta pausada). */
function pagarManual() {
  const plan = (billingData && billingData.plan_actual) || 'STARTER';
  iniciarCheckout(plan);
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
        '<td>#'+id+'</td>'+
        '<td style="font-weight:500;">'+nombre+'</td>'+
        '<td>'+usuario+'</td>'+
        '<td>'+planBadge(rol)+'</td>'+
        '<td>'+email+'</td>'+
        '<td>'+(activo==='S'?statusBadge('activo'):statusBadge('inactivo'))+'</td>'+
        '<td><div style="display:flex;gap:4px;">'+
          '<button class="btn btn-ghost btn-sm" onclick="editarUsuario('+id+')" title="Editar"><i class="fas fa-pen" style="font-size:10px;"></i></button>'+
          '<button class="btn btn-ghost btn-sm" onclick="eliminarUsuario('+id+',\''+nombre.replace(/'/g,"\\'")+'\')" title="Eliminar" style="color:var(--danger,#ef4444);"><i class="fas fa-trash" style="font-size:10px;"></i></button>'+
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
      '<td style="font-size:12px;color:var(--text-muted);white-space:nowrap;">'+ts+'</td>'+
      '<td style="font-weight:500;">'+usuario+'</td>'+
      '<td>'+statusBadge(accion.toLowerCase())+'</td>'+
      '<td>'+entidad+'</td>'+
      '<td style="max-width:250px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;" title="'+detalle+'">'+detalle+'</td>'+
      '<td style="font-size:11px;color:var(--text-muted);">'+ip+'</td>'+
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

  const labels=['Lun','Mar','Mie','Jue','Vie','Sab','Dom'];
  const demoPedidos=[45,52,38,65,58,72,48];
  const demoRevenue=[12400,15600,9800,18200,14300,21500,11200];

  const renderCharts=(pedData,revData)=>{
    pedidosChart=new Chart(document.getElementById('chartPedidos'),{type:'line',data:{labels:labels,datasets:[{label:'Pedidos',data:pedData,borderColor:'#6366f1',backgroundColor:'rgba(99,102,241,0.05)',fill:true,tension:.4,pointRadius:3,pointBackgroundColor:'#6366f1',borderWidth:2}]},options:{responsive:true,plugins:{legend:{display:false}},scales:{x:{grid:{color:gridC},ticks:{color:tickC,font:{size:10}}},y:{grid:{color:gridC},ticks:{color:tickC,font:{size:10}}}}}});
    revenueChart=new Chart(document.getElementById('chartRevenue'),{type:'bar',data:{labels:labels,datasets:[{label:'Revenue',data:revData,backgroundColor:'rgba(245,158,11,0.15)',borderColor:'rgba(245,158,11,0.4)',borderWidth:1,borderRadius:4}]},options:{responsive:true,plugins:{legend:{display:false}},scales:{x:{grid:{display:false},ticks:{color:tickC,font:{size:10}}},y:{grid:{color:gridC},ticks:{color:tickC,font:{size:10},callback:v=>'$'+(v/1000)+'k'}}}}});
  };

  apiGet(`/api/dashboard/${HEADERS['X-Emp-Id']}/charts`).then(res=>{
    if(res&&res.success&&res.data){
      renderCharts(res.data.pedidos||demoPedidos,res.data.revenue||demoRevenue);
    }else{
      renderCharts(demoPedidos,demoRevenue);
    }
  }).catch(()=>renderCharts(demoPedidos,demoRevenue));
}

function initCancelChart(){
  if(cancelChart)cancelChart.destroy();
  const t=getTheme();
  const gridC=t==='dark'?'rgba(26,26,34,0.8)':'rgba(200,200,210,0.3)';
  const tickC=t==='dark'?'#4a4a5a':'#6b7280';
  cancelChart=new Chart(document.getElementById('chartCancelaciones'),{type:'bar',data:{labels:['Ene','Feb','Mar','Abr','May','Jun','Jul'],datasets:[{label:'Cancelaciones',data:[32,28,41,35,52,38,47],backgroundColor:'rgba(239,68,68,0.15)',borderColor:'rgba(239,68,68,0.4)',borderWidth:1,borderRadius:4}]},options:{responsive:true,plugins:{legend:{display:false}},scales:{x:{grid:{display:false},ticks:{color:tickC,font:{size:10}}},y:{grid:{color:gridC},ticks:{color:tickC,font:{size:10}}}}}});
}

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
    if(!res.data||!res.data.length||!dashboardMap)return;
    res.data.forEach(d=>{
      const lat=d.TRK_LATITUD||19.43;
      const lng=d.TRK_LONGITUD||-99.13;
      const nombre=(d.CHO_NOMBRE||'')+' '+(d.CHO_APELLIDO||'');
      L.circleMarker([lat,lng],{radius:6,color:'#10b981',fillColor:'#10b981',fillOpacity:0.9,weight:2})
        .addTo(dashboardMap)
        .bindPopup('<b>'+nombre+'</b><br>GPS: '+lat.toFixed(4)+', '+lng.toFixed(4)+'<br>Vel: '+(d.TRK_VELOCIDAD||0)+' km/h');
    });
    if(res.data.length>1){
      const bounds=L.latLngBounds(res.data.map(d=>[d.TRK_LATITUD,d.TRK_LONGITUD]));
      dashboardMap.fitBounds(bounds.pad(0.2));
    }
  }).catch(()=>{
    apiGet(`/api/choferes?emp_id=${HEADERS['X-Emp-Id']}`).then(res=>{
      if(!res.data||!dashboardMap)return;
      res.data.forEach(c=>{
        const lat=19.43+(Math.random()-0.5)*0.08;
        const lng=-99.13+(Math.random()-0.5)*0.08;
        const nombre=c.CHF_NOMBRE||c.nombre||'-';
        L.circleMarker([lat,lng],{radius:5,color:'#6366f1',fillColor:'#6366f1',fillOpacity:0.7}).addTo(dashboardMap).bindPopup('<b>'+nombre+'</b>');
      });
    }).catch(()=>{});
  });
}

function initActivityFeed(){
  const el=document.getElementById('activityFeed');
  if(!el)return;
  const acts=[
    {time:'Hace 5 min',text:'Carlos Lopez entrego PED-2840 en Polanco',dot:'green'},
    {time:'Hace 12 min',text:'Nuevo pedido PED-2851 creado para Transporte MX',dot:''},
    {time:'Hace 25 min',text:'Maria Garcia inicio ruta zona Condesa',dot:'yellow'},
    {time:'Hace 40 min',text:'Factura FAC-003 timbrada - Rapido Express',dot:'green'},
    {time:'Hace 1 hr',text:'Ticket #1 abierto: Error en facturacion CFDI',dot:'red'}
  ];
  el.innerHTML=acts.map(a=>'<div style="display:flex;gap:12px;padding:10px 0;border-bottom:1px solid var(--border-primary);"><div class="activity-dot '+a.dot+'"></div><div style="flex:1;"><div style="font-size:12px;font-weight:400;">'+a.text+'</div><div style="font-size:10px;color:var(--text-muted);margin-top:2px;">'+a.time+'</div></div></div>').join('');
}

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
    const color=z.ZON_COLOR||'#6366f1';
    const tarifaBase=(z.tarifas&&z.tarifas.length>0)?z.tarifas.find(t=>t.ZTA_SERVICIO==='ESTANDAR')||z.tarifas[0]:null;
    const precio=tarifaBase?'$'+parseFloat(tarifaBase.ZTA_MONTO_BASE||0).toFixed(0):'-';
    L.circle([lat,lng],{radius:radio*1000,color:color,fillColor:color,fillOpacity:0.1,weight:2}).addTo(rutasMap).bindPopup('<b>'+z.ZON_NOMBRE+'</b><br>Radio: '+radio+'km<br>Tarifa base: '+precio);
  });
}

function renderZonasList(){
  const container=document.getElementById('zonasList');
  if(!container)return;
  if(DB_ZONAS.length===0){container.innerHTML='<div style="text-align:center;padding:20px;color:var(--text-muted);font-size:12px;">No hay zonas configuradas</div>';return;}
  container.innerHTML=DB_ZONAS.map(z=>{
    const tarifa=(z.tarifas&&z.tarifas.length>0)?z.tarifas.find(t=>t.ZTA_SERVICIO==='ESTANDAR')||z.tarifas[0]:null;
    const precio=tarifa?'$'+parseFloat(tarifa.ZTA_MONTO_BASE||0).toFixed(0):'-';
    const servicios=(z.tarifas||[]).map(t=>'<span style="font-size:9px;padding:2px 6px;border-radius:4px;background:var(--bg-tertiary);border:1px solid var(--border-primary);color:var(--text-muted);">'+t.ZTA_SERVICIO+' $'+parseFloat(t.ZTA_MONTO_BASE||0).toFixed(0)+'</span>').join(' ');
    return '<div style="display:flex;justify-content:space-between;align-items:center;padding:12px 0;border-bottom:1px solid var(--border-primary);">'+
      '<div style="display:flex;align-items:center;gap:10px;flex:1;min-width:0;">'+
        '<div style="width:10px;height:10px;border-radius:50%;background:'+z.ZON_COLOR+';flex-shrink:0;"></div>'+
        '<div style="min-width:0;">'+
          '<div style="font-size:12px;font-weight:500;">'+z.ZON_NOMBRE+'</div>'+
          '<div style="font-size:10px;color:var(--text-muted);">Radio: '+z.ZON_RADIO_KM+'km</div>'+
          '<div style="margin-top:4px;display:flex;gap:4px;flex-wrap:wrap;">'+servicios+'</div>'+
        '</div>'+
      '</div>'+
      '<div style="text-align:right;display:flex;align-items:center;gap:12px;">'+
        '<div><div style="font-size:14px;font-weight:600;color:var(--text-primary);">'+precio+'</div><div style="font-size:9px;color:var(--text-muted);">base envio</div></div>'+
        '<div style="display:flex;gap:4px;">'+
          '<button class="btn btn-ghost btn-sm" onclick="editarZona('+z.ZON_ID+')" title="Editar" style="padding:4px 8px;"><i class="fas fa-pen" style="font-size:10px;"></i></button>'+
          '<button class="btn btn-ghost btn-sm" onclick="eliminarZona('+z.ZON_ID+',\''+z.ZON_NOMBRE.replace(/'/g,"\\'")+'\')" title="Eliminar" style="padding:4px 8px;color:var(--danger,#ef4444);"><i class="fas fa-trash" style="font-size:10px;"></i></button>'+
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
  if(hdr)hdr.innerHTML='<i class="fas fa-edit" style="margin-right:8px;color:var(--accent);"></i> Editar Zona: '+zona.ZON_NOMBRE;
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
    renderClientes();renderCFDI();renderEmpresaFiscal();renderPagos();loadBilling();renderUsuarios();renderAudit();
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
      <td style="padding:10px 12px;font-size:13px;">${r.REFREFERRED_NAME||'N/A'}</td>
      <td style="padding:10px 12px;font-size:12px;color:var(--text-muted);">${r.REFREFERRED_EMAIL||'N/A'}</td>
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
  renderClientes();renderCFDI();renderEmpresaFiscal();renderPagos();loadBilling();renderUsuarios();renderAudit();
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
    const mcT=document.getElementById('mc-tenants');
    if(d.scope==='tenant'){
      // Un tenant solo ve SUS numeros: en lugar de "Tenants Totales" (dato global
      // de la plataforma) la tarjeta muestra los pedidos de su empresa.
      mcT.textContent=d.total_orders||0;
      if(mcT.nextElementSibling)mcT.nextElementSibling.textContent='Pedidos de tu empresa'+(d.tenant_country?' ('+d.tenant_country+')':'');
    }else{
      mcT.textContent=d.total_tenants||0;
    }
    document.getElementById('mc-countries').textContent=(d.countries_supported||[]).length;
    const totalDocs=(d.fiscal_documents||[]).reduce((s,x)=>s+x.count,0);
    document.getElementById('mc-docs').textContent=totalDocs;
    const totalMethods=(d.payment_methods||[]).reduce((s,x)=>s+x.methods,0);
    document.getElementById('mc-methods').textContent=totalMethods;
    const fiscalGrid=document.getElementById('mc-fiscal-grid');
    if(fiscalGrid&&(d.fiscal_configured||[]).length){
      const flags={MX:'🇲🇽',BR:'🇧🇷',CO:'🇨🇴',AR:'🇦🇷',CL:'🇨🇱',PE:'🇵🇪',UY:'🇺🇾',EC:'🇪🇨'};
      fiscalGrid.innerHTML=d.fiscal_configured.map(x=>`<div style="padding:6px 12px;border-radius:8px;background:var(--accent-bg);font-size:12px;"><strong>${flags[x.country]||''} ${x.country}</strong> <span style="color:var(--text-muted);">${x.tenants} tenant(s)</span></div>`).join('');
    }else if(fiscalGrid){
      fiscalGrid.innerHTML='<span style="font-size:12px;color:var(--text-muted);">No hay configuracion fiscal ainda</span>';
    }
    const payGrid=document.getElementById('mc-payment-grid');
    if(payGrid&&(d.payment_methods||[]).length){
      const flags={MX:'🇲🇽',BR:'🇧🇷',CO:'🇨🇴',AR:'🇦🇷',CL:'🇨🇱',PE:'🇵🇪',UY:'🇺🇾',EC:'🇪🇨'};
      payGrid.innerHTML=d.payment_methods.map(x=>`<div style="padding:6px 12px;border-radius:8px;background:var(--success-bg);font-size:12px;"><strong>${flags[x.country]||''} ${x.country}</strong> <span style="color:var(--text-muted);">${x.methods} metodo(s)</span></div>`).join('');
    }else if(payGrid){
      payGrid.innerHTML='<span style="font-size:12px;color:var(--text-muted);">Cargando metodos de pago...</span>';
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
        marker.bindPopup(escHtml(data.nombre));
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
        <td><span style="font-size:10px;padding:2px 8px;border-radius:10px;background:${prioridadColors[t.TICKET_PRIORIDAD] || 'var(--text-muted)'}22;color:${prioridadColors[t.TICKET_PRIORIDAD] || 'var(--text-muted)'};">${t.TICKET_PRIORIDAD || ''}</span></td>
        <td><span style="font-size:10px;padding:2px 8px;border-radius:10px;background:${estadoColors[t.TICKET_ESTADO] || 'var(--text-muted)'}22;color:${estadoColors[t.TICKET_ESTADO] || 'var(--text-muted)'};">${t.TICKET_ESTADO || ''}</span></td>
        <td style="font-size:11px;">${escHtml(t.TICKET_ASIGNADO_A || '-')}</td>
        <td style="font-size:10px;color:var(--text-muted);">${t.TICKET_FECHA_CREACION ? new Date(t.TICKET_FECHA_CREACION).toLocaleDateString() : ''}</td>
        <td><button class="btn btn-ghost btn-sm" onclick="viewTicket(${t.TICKET_ID})" style="font-size:10px;"><i class="fas fa-eye"></i></button></td>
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

async function saveAdminConfig() {
  const configInputs = document.querySelectorAll('#section-config .input');
  const configToggles = document.querySelectorAll('#section-config .toggle');
  const config = {
    coverage_radius_km: configInputs[0] ? parseFloat(configInputs[0].value) : 50,
    max_delivery_time_min: configInputs[1] ? parseInt(configInputs[1].value) : 120,
    max_retries: configInputs[2] ? parseInt(configInputs[2].value) : 3,
    base_rate: configInputs[3] ? parseFloat(configInputs[3].value) : 45,
    gps_interval_sec: configInputs[4] ? parseInt(configInputs[4].value) : 30,
    min_precision_m: configInputs[5] ? parseInt(configInputs[5].value) : 10,
    geofencing: configToggles[0] ? configToggles[0].classList.contains('active') : true,
    speed_alerts: configToggles[1] ? configToggles[1].classList.contains('active') : true,
    service_interval_km: configInputs[6] ? parseInt(configInputs[6].value) : 10000,
    pre_service_alert_km: configInputs[7] ? parseInt(configInputs[7].value) : 500,
    maintenance_notifications: configToggles[2] ? configToggles[2].classList.contains('active') : true,
    auto_assign_inspection: configToggles[3] ? configToggles[3].classList.contains('active') : false,
  };
  try {
    // Endpoint propio del tenant (/api/saas/config es solo superadmin)
    const result = await apiPost('/api/tenant/config', config);
    if (result && result.success) showToast('Configuracion guardada', 'success');
    else showToast('Error al guardar', 'error');
  } catch(e) { showToast('Error de conexion', 'error'); }
}

async function loadAdminConfig() {
  try {
    const res = await fetch(API_BASE + '/api/tenant/config', { headers: HEADERS });
    if (!res.ok) return;
    const body = await res.json();
    const cfg = (body && body.data) || {};
    const inputs = document.querySelectorAll('#section-config .input');
    const set = (i, v) => { if (inputs[i] && v !== undefined && v !== null) inputs[i].value = v; };
    set(0, cfg.coverage_radius_km); set(1, cfg.max_delivery_time_min);
    set(2, cfg.max_retries); set(3, cfg.base_rate); set(4, cfg.gps_interval_sec);
    set(5, cfg.min_precision_m); set(6, cfg.service_interval_km);
    set(7, cfg.pre_service_alert_km);
  } catch(e) { /* best-effort: si no hay config guardada se quedan los defaults */ }
}
document.addEventListener('DOMContentLoaded', loadAdminConfig);

/* ==========================================
   PAGOS: COBRO OXXO/SPEI Y CONCILIACION BANCARIA (w5)
   Bloque independiente: no toca renderPagos() ni el resto del panel.
   ========================================== */
function abrirCobroPedido(){
  ['cobroPedidoId'].forEach(i=>{const e=document.getElementById(i);if(e)e.value='';});
  const out=document.getElementById('cobroResultado');if(out)out.innerHTML='';
  openModal('modalCobroPedido');
}
function generarCobroPedido(){
  const ped=parseInt(document.getElementById('cobroPedidoId').value,10);
  const metodo=document.getElementById('cobroMetodo').value;
  const out=document.getElementById('cobroResultado');
  if(!ped){showToast('Captura el numero (ID) del pedido','error');return;}
  out.innerHTML='<div style="color:var(--text-muted);font-size:12px;">Generando con Stripe...</div>';
  apiPost('/api/pedidos/'+ped+'/pago/'+metodo,{}).then(res=>{
    if(!res.success){out.innerHTML='<div style="color:var(--danger);font-size:13px;">'+escHtml(res.error||'No se pudo generar')+'</div>';return;}
    let h='<div class="card" style="padding:14px;font-size:13px;line-height:1.9;">';
    h+='<div><strong>Monto:</strong> '+cfdiMoney(res.monto)+' MXN'+(res.reutilizada?' <span class="badge badge-info">referencia vigente</span>':'')+'</div>';
    if(res.tipo==='OXXO'){
      h+='<div><strong>Referencia OXXO:</strong> <span style="font-family:monospace;">'+escHtml(res.referencia)+'</span></div>';
      if(res.expira)h+='<div><strong>Vence:</strong> '+escHtml(new Date(res.expira*1000).toLocaleString('es-MX'))+'</div>';
      if(res.voucher_url&&/^https:\/\//.test(res.voucher_url))h+='<div><a href="'+escHtml(res.voucher_url)+'" target="_blank" rel="noopener">Abrir ficha de pago</a></div>';
    }else{
      h+='<div><strong>CLABE:</strong> <span style="font-family:monospace;">'+escHtml(res.clabe||'-')+'</span> ('+escHtml(res.banco||'')+')</div>';
      h+='<div><strong>Referencia:</strong> <span style="font-family:monospace;">'+escHtml(res.referencia||'-')+'</span></div>';
      if(res.instrucciones_url&&/^https:\/\//.test(res.instrucciones_url))h+='<div><a href="'+escHtml(res.instrucciones_url)+'" target="_blank" rel="noopener">Ver instrucciones</a></div>';
    }
    h+='<div style="color:var(--text-muted);font-size:11px;">El pago se confirma solo cuando Stripe avisa (webhook); entonces el pedido queda pagado y conciliado.</div></div>';
    out.innerHTML=h;
    if(typeof renderPagos==='function')renderPagos();
  });
}
function abrirConciliacion(){
  const f=document.getElementById('concArchivo');if(f)f.value='';
  const r=document.getElementById('concResultados');if(r)r.innerHTML='';
  openModal('modalConciliacion');
}
function subirEstadoCuenta(){
  const f=document.getElementById('concArchivo');
  if(!f||!f.files||!f.files[0]){showToast('Selecciona el archivo CSV del banco','error');return;}
  const cols={};
  [['fecha','concColFecha'],['monto','concColMonto'],['referencia','concColRef'],['concepto','concColConcepto']].forEach(([k,id])=>{const v=(document.getElementById(id).value||'').trim();if(v)cols[k]=v;});
  const fd=new FormData();
  fd.append('archivo',f.files[0]);
  fd.append('columnas',JSON.stringify(cols));
  const ff=(document.getElementById('concFormatoFecha').value||'').trim();if(ff)fd.append('formato_fecha',ff);
  const out=document.getElementById('concResultados');
  out.innerHTML='<div style="color:var(--text-muted);font-size:12px;">Conciliando...</div>';
  fetch(API_BASE+'/api/pagos/conciliacion/estado-cuenta',{method:'POST',body:fd}).then(r=>r.json()).then(res=>{
    if(!res.success){out.innerHTML='<div style="color:var(--danger);font-size:13px;">'+escHtml(res.error||'Error')+'</div>';return;}
    pintarConciliacion(res.data);
    if(typeof renderPagos==='function')renderPagos();
  }).catch(()=>{out.innerHTML='<div style="color:var(--danger);">Error de red</div>';});
}
function pintarConciliacion(d){
  const out=document.getElementById('concResultados');
  const fila=m=>'<td>'+escHtml(m.fecha)+'</td><td>'+cfdiMoney(m.monto)+'</td><td style="font-family:monospace;font-size:11px;">'+escHtml(m.referencia||'')+'</td><td style="font-size:11px;">'+escHtml(m.concepto||'')+'</td>';
  let h='<div style="display:flex;gap:12px;margin:8px 0 12px;font-size:12px;flex-wrap:wrap;">'+
    '<span class="badge badge-success">Conciliados: '+d.conciliados.length+'</span>'+
    '<span class="badge badge-warning">Dudosos: '+d.dudosos.length+'</span>'+
    '<span class="badge badge-gray">Sin coincidencia: '+d.sin_coincidencia.length+'</span>'+
    (d.duplicados?'<span class="badge badge-info">Ya cargados: '+d.duplicados+'</span>':'')+
    (d.filas_con_error&&d.filas_con_error.length?'<span class="badge badge-danger">Filas ilegibles: '+d.filas_con_error.length+'</span>':'')+'</div>';
  if(d.conciliados.length)h+='<h4 style="font-size:12px;margin:8px 0;">Conciliados</h4><table><thead><tr><th>Fecha</th><th>Monto</th><th>Referencia</th><th>Concepto</th><th>Pago</th><th>Criterio</th></tr></thead><tbody>'+d.conciliados.map(m=>'<tr>'+fila(m)+'<td>#'+parseInt(m.pago.trp_id,10)+' '+escHtml(m.pago.metodo||'')+'</td><td>'+escHtml(m.criterio==='REFERENCIA'?'referencia':'monto y fecha')+'</td></tr>').join('')+'</tbody></table>';
  if(d.dudosos.length)h+='<h4 style="font-size:12px;margin:12px 0 8px;">Dudosos (elige el pago correcto)</h4><table><thead><tr><th>Fecha</th><th>Monto</th><th>Referencia</th><th>Concepto</th><th>Candidatos</th></tr></thead><tbody>'+d.dudosos.map(m=>'<tr>'+fila(m)+'<td>'+m.candidatos.map(c=>'<button class="btn btn-ghost btn-sm" style="margin:2px;" onclick="conciliarManual('+parseInt(m.mov_id,10)+','+parseInt(c.trp_id,10)+',this)">#'+parseInt(c.trp_id,10)+' '+escHtml((c.metodo||'')+' '+cfdiMoney(c.monto)+' '+(c.fecha||'').substring(0,10))+'</button>').join('')+'</td></tr>').join('')+'</tbody></table>';
  if(d.sin_coincidencia.length)h+='<h4 style="font-size:12px;margin:12px 0 8px;">Sin coincidencia</h4><table><thead><tr><th>Fecha</th><th>Monto</th><th>Referencia</th><th>Concepto</th><th>Conciliar con pago #</th></tr></thead><tbody>'+d.sin_coincidencia.map(m=>'<tr>'+fila(m)+'<td><input class="input" type="number" style="width:90px;display:inline-block;" id="concManual'+parseInt(m.mov_id,10)+'"> <button class="btn btn-ghost btn-sm" onclick="conciliarManual('+parseInt(m.mov_id,10)+',parseInt(document.getElementById(\'concManual'+parseInt(m.mov_id,10)+'\').value,10),this)">OK</button></td></tr>').join('')+'</tbody></table>';
  out.innerHTML=h;
}
function conciliarManual(movId,trpId,btn){
  if(!trpId){showToast('Indica el ID del pago','error');return;}
  apiPost('/api/pagos/conciliacion/'+movId+'/conciliar',{trp_id:trpId}).then(res=>{
    if(res.success){showToast('Movimiento conciliado con el pago #'+trpId,'success');const tr=btn&&btn.closest('tr');if(tr)tr.style.opacity='0.4';if(typeof renderPagos==='function')renderPagos();}
    else showToast(escHtml(res.error||'No se pudo conciliar'),'error');
  });
}
