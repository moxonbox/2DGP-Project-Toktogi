// Pymunk 7.2 x64 contact-query ABI; physics and callback order remain Chipmunk-owned.
#include <cstdint>
struct cpSpace;struct cpShape;struct cpContactPointSet;
using PhysicsQuery=unsigned char(*)(cpSpace*,cpShape*,void(*)(cpShape*,cpContactPointSet*,void*),void*);
struct PhysicsContactRow {UINT query,reserved;std::uint64_t shape;double nx,ny;};
static_assert(sizeof(PhysicsContactRow)==32,"Unexpected contact row ABI");
struct PhysicsContacts {
    UINT query=0,total=0,capacity=0;bool failed=false;
    std::vector<PhysicsContactRow> rows;
};
static void physics_contact(cpShape* shape,cpContactPointSet* points,void* data) noexcept {
    auto& state=*static_cast<PhysicsContacts*>(data);
    if(state.failed)return;
    if(!shape||!points||state.total==65536){state.failed=true;return;}
    double normal[2];memcpy(normal,reinterpret_cast<const unsigned char*>(points)+8,sizeof(normal));
    if(!std::isfinite(normal[0])||!std::isfinite(normal[1])){state.failed=true;return;}
    state.total++;
    if(state.rows.size()<state.capacity){
        try{state.rows.push_back({state.query,0,reinterpret_cast<std::uintptr_t>(shape),-normal[0],-normal[1]});}
        catch(...){state.failed=true;}
    }
}
EXPORT int cpu_physics_contacts(PhysicsQuery query,cpSpace* space,cpShape* const* shapes,UINT count,
                               PhysicsContactRow* output,UINT capacity,UINT* written){
    try{
        if(!query||!space||!shapes||!count||count>1024||!output||!capacity||capacity>65536||!written)
            throw std::runtime_error("Invalid native contact-query buffers");
        for(UINT i=0;i<count;i++)if(!shapes[i])throw std::runtime_error("Null native contact shape");
        PhysicsContacts state;state.capacity=capacity;state.rows.reserve(std::min(capacity,UINT(1024)));
        for(UINT i=0;i<count;i++){state.query=i;query(space,shapes[i],physics_contact,&state);if(state.failed)break;}
        if(state.failed)throw std::runtime_error("Native contact-query result budget or normal is invalid");
        if(state.total>capacity){*written=state.total;return 2;}
        memcpy(output,state.rows.data(),state.rows.size()*sizeof(PhysicsContactRow));*written=state.total;return 1;
    }catch(const std::exception& ex){error=ex.what();return 0;}
}
