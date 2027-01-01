async function deletePost(button){
    if(button.disabled||!await appConfirm('Delete post', 'Delete this post? This cannot be undone.'))return;
    button.disabled=true;
    try{
        const response=await fetch('/api/post/delete',{method:'POST',
            headers:{'Content-Type':'application/json'},body:JSON.stringify({post_id:button.dataset.id})});
        if(!response.ok||!(await response.json()).success)throw Error();
        location.replace('/posts');
    }catch(error){
        button.disabled=false;
        showToast('Could not delete this post. Please try again.','error');
    }
}
