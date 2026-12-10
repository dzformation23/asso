document.querySelectorAll("[data-pharmacy-filter]").forEach((button) => {
  button.addEventListener("click", () => {
    document.querySelectorAll(".pd-pharmacy-card").forEach((card) => {
      card.style.display = "grid";
    });
  });
});

function togglePharmacyPassword(inputId, button) {
  const input = document.getElementById(inputId);
  if (!input) return;
  input.type = input.type === "password" ? "text" : "password";
  button.setAttribute("aria-label", input.type === "password" ? "Afficher le mot de passe" : "Masquer le mot de passe");
}
