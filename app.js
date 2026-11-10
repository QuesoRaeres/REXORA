'use strict';

const helloButton = document.getElementById('hello-button');
const helloMessage = document.getElementById('hello-message');

helloButton.addEventListener('click', () => {
  helloMessage.textContent = '¡Hola! Gracias por ser parte del comienzo de REXORA.';
});
