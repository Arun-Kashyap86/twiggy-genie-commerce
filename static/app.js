const $ = id => document.getElementById(id);
let token = localStorage.getItem('twiggy_token'), profile, busy = false;
let session = sessionStorage.getItem('twiggy_session') || crypto.randomUUID();
sessionStorage.setItem('twiggy_session',session);
async function api(path, body, method) {
  const res = await fetch(path,{method:method || (body === undefined ? 'GET':'POST'),
    headers:{'Content-Type':'application/json', ...(token ? {Authorization:'Bearer '+token}:{})},
    ...(body === undefined ? {} : {body:JSON.stringify(body)})});
  if (!res.ok) { let e = await res.json().catch(()=>({})); throw Error(e.detail || 'Request failed'); }
  return res.json();
}
function showProfile(p) {
  profile=p;
  $('profileInfo').replaceChildren();
  for(const line of [p.city, 'Diet · '+p.diet, 'Avoid · '+(p.allergens.join(', ') || 'None'), 'Budget · ₹'+p.budget]){
    let div=document.createElement('div'); div.textContent=line; $('profileInfo').append(div);
  }
}
function showCart(cart) {
  const box=$('cartItems'); box.replaceChildren(); box.className=cart.items.length?'':'empty';
  if(!cart.items.length) box.textContent='Your cart is empty. Ask Genie to find a meal.';
  for(const item of cart.items){
    const row=document.createElement('div'); row.className='item';
    const name=document.createElement('span'); name.textContent=item.quantity+' × '+item.name;
    const price=document.createElement('strong'); price.textContent='₹'+item.subtotal;
    row.append(name,price); box.append(row);
  }
  $('total').textContent='₹'+cart.total;
}
async function init(){
  if(token){try{showProfile(await api('/api/profile')); showCart(await api('/api/cart'));return;}catch(e){token=null;}}
  const r=await api('/api/eval/token',{diet:'veg',allergens:[],city:'Bengaluru',budget:500});
  token=r.token; localStorage.setItem('twiggy_token',token); showProfile(await api('/api/profile')); showCart({items:[],total:0});
}
function bubble(text,who){
  const b=document.createElement('div'); b.className='bubble '+who; b.textContent=text;
  $('messages').append(b); $('messages').scrollTop=$('messages').scrollHeight; return b;
}
async function track(id){
  $('tracking').hidden=false; $('orderId').textContent=id;
  async function refresh(){
    try{const o=await api('/api/orders/'+id); $('status').textContent=o.status.replaceAll('_',' '); 
      if(!['DELIVERED','CANCELLED'].includes(o.status)) setTimeout(refresh,5000);
    }catch(e){$('status').textContent=e.message;}
  } refresh();
}
async function send(text){
  if(busy || !text.trim()) return;
  busy=true; $('send').disabled=true; $('message').value=''; bubble(text,'user');
  let answer;
  try{
    const res=await fetch('/api/chat',{method:'POST',headers:{'Content-Type':'application/json',Authorization:'Bearer '+token},
      body:JSON.stringify({message:text,session})});
    if(!res.ok) throw Error('Chat request failed');
    const reader=res.body.getReader(), decoder=new TextDecoder(); let buf='';
    while(true){
      const {done,value}=await reader.read(); if(done)break;
      buf+=decoder.decode(value,{stream:true});
      const parts=buf.split('\n\n'); buf=parts.pop();
      for(const part of parts){
        if(!part.startsWith('data: '))continue;
        const ev=JSON.parse(part.slice(6));
        if(ev.type==='tool'){
          const t=document.createElement('div');t.className='trace';
          t.textContent='↳ '+ev.name+' '+JSON.stringify(ev.arguments); $('messages').append(t);
        }
        if(ev.type==='text'){if(!answer)answer=bubble('','bot');answer.textContent+=ev.text;}
        if(ev.type==='cart')showCart(ev.cart);
        if(ev.type==='order')track(ev.order_id);
        $('messages').scrollTop=$('messages').scrollHeight;
      }
    }
    showCart(await api('/api/cart'));
  }catch(e){bubble(e.message,'bot');}
  finally{busy=false;$('send').disabled=false;$('message').focus();}
}
$('chatForm').addEventListener('submit',e=>{e.preventDefault();send($('message').value);});
document.querySelectorAll('#chips button').forEach(b=>b.onclick=()=>send(b.textContent));
function fill(){
  $('city').value=profile.city;$('address').value=profile.address || ''; $('diet').value=profile.diet;
  $('allergens').value=profile.allergens.join(', ');$('budget').value=profile.budget;
  $('lat').value=profile.lat ?? ''; $('lng').value=profile.lng ?? '';
}
$('city').onchange=()=>{$('lat').value='';$('lng').value='';};
function formProfile(){
  const p={city:$('city').value,address:$('address').value,diet:$('diet').value,
    allergens:$('allergens').value.split(',').map(x=>x.trim()).filter(Boolean),budget:Number($('budget').value)};
  if($('lat').value !== '' && $('lng').value !== ''){p.lat=Number($('lat').value);p.lng=Number($('lng').value);}
  return p;
}
$('profileButton').onclick=()=>{fill();$('error').textContent='';$('profileDialog').showModal();};
$('close').onclick=()=>$('profileDialog').close();
$('profileForm').onsubmit=async e=>{e.preventDefault();try{showProfile(await api('/api/profile',formProfile(),'PATCH'));
  showCart(await api('/api/cart'));$('profileDialog').close();}catch(e){$('error').textContent=e.message;}};
async function auth(kind){
  try{
    const body={email:$('email').value,password:$('password').value};
    if(kind==='signup')body.profile=formProfile();
    const r=await api('/api/auth/'+kind,body);token=r.token;localStorage.setItem('twiggy_token',token);
    showProfile(r.profile);showCart(await api('/api/cart'));$('profileDialog').close();
    session=crypto.randomUUID();sessionStorage.setItem('twiggy_session',session);
  }catch(e){$('error').textContent=e.message;}
}
$('login').onclick=()=>auth('login');$('signup').onclick=()=>auth('signup');
init().catch(e=>bubble('Unable to start: '+e.message,'bot'));
