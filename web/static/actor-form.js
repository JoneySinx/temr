for (const form of document.querySelectorAll('form[data-profile-form]')) {
    const list = form.querySelector('[data-profile-links]');
    const template = form.querySelector('[data-link-template]');
    form.querySelector('[data-link-add]').addEventListener('click', () => {
        const row = template.content.firstElementChild.cloneNode(true);
        list.append(row);
        row.querySelector('[name=link_url]').focus();
    });
    list.addEventListener('click', event => {
        event.target.closest('[data-link-remove]')?.closest('.profile-link-row')?.remove();
    });
    bindCatalogForm(form, form.querySelector('.profile-form-error'), {
        avatar: form.closest('#actorEditModal')?.querySelector('.profile-file')
    });
}
