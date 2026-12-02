const message = document.getElementById('loginMessage');
const login = document.getElementById('loginForm');
const change = document.getElementById('changeForm');

async function request(path, data) {
  const response = await fetch('/api/' + path, data === undefined ? {} : {
    method: 'POST', headers: {'Content-Type': 'application/json', 'X-ImmiScan': '1'}, body: JSON.stringify(data)
  });
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || `Request failed (${response.status}).`);
  return result;
}

request('session').then(result => {
  login.hidden = result.must_change;
  change.hidden = !result.must_change;
}).catch(error => { message.textContent = error.message; });

login.addEventListener('submit', async event => {
  event.preventDefault();
  message.textContent = '';
  const submit = login.querySelector('button[type="submit"]');
  submit.disabled = true;
  try {
    await request('login', {username: login.elements.username.value, password: login.elements.password.value});
    location.reload();
  } catch (error) {
    message.textContent = error.message;
    submit.disabled = false;
  }
});

change.addEventListener('submit', async event => {
  event.preventDefault();
  message.textContent = '';
  if (change.elements.new_password.value !== change.elements.confirm_password.value) {
    message.textContent = 'New passwords do not match.';
    return;
  }
  const submit = change.querySelector('button[type="submit"]');
  submit.disabled = true;
  try {
    await request('change-password', {current_password: change.elements.current_password.value,
                                      new_password: change.elements.new_password.value});
    location.reload();
  } catch (error) {
    message.textContent = error.message;
    submit.disabled = false;
  }
});

document.getElementById('loginLogout').addEventListener('click', async () => {
  try { await request('logout', {}); location.reload(); }
  catch (error) { message.textContent = error.message; }
});
