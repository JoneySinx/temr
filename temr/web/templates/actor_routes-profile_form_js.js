<script>
(function(){
    document.querySelectorAll('form[data-profile-form]').forEach(function(form){
        var button=form.querySelector('button[type=submit]'),notice=form.querySelector('.profile-form-error'),label=button.textContent;
        var modal=form.closest('#actorEditModal'),avatar=modal&&modal.querySelector('.profile-file');
        var list=form.querySelector('[data-profile-links]'),add=form.querySelector('[data-link-add]');
        if(list&&add){
            add.addEventListener('click',function(){
                var row=document.createElement('div');row.className='profile-link-row';
                row.innerHTML='<label class="profile-field">Name <span>(optional)</span><input class="em-input" name="link_label" maxlength="200" placeholder="Website, Instagram, shop…"></label><label class="profile-field">URL<input class="em-input" name="link_url" inputmode="url" placeholder="https://example.com"></label><button class="profile-link-remove" type="button" data-link-remove>Remove</button>';
                list.appendChild(row);row.querySelector('[name=link_url]').focus();
            });
            list.addEventListener('click',function(event){var remove=event.target.closest('[data-link-remove]');if(remove)remove.closest('.profile-link-row').remove();});
        }
        form.addEventListener('submit',async function(event){
            event.preventDefault();if(button.disabled)return;form.dataset.saving='true';button.disabled=true;button.textContent='Saving…';notice.hidden=true;if(avatar)avatar.disabled=true;
            try{
                var response=await fetch(form.action,{method:'POST',body:new FormData(form),headers:{'Accept':'application/json'}});
                var data=await response.json().catch(function(){return {};});
                if(!response.ok||!data.success)throw new Error(data.error||'Could not confirm the save. Please retry.');
                return openSavedResult(data.redirect);
            }catch(error){form.dataset.saving='false';notice.textContent=error.message||'Could not confirm the save. Check your connection before retrying.';notice.hidden=false;notice.scrollIntoView({block:'nearest'});button.disabled=false;button.textContent=label;if(avatar)avatar.disabled=false;}
        });
        window.addEventListener('pageshow',function(){form.dataset.saving='false';button.disabled=false;button.textContent=label;if(avatar)avatar.disabled=false;});
    });
})();
</script>